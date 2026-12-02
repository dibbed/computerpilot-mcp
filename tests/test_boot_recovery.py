from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.file_lock import exclusive_file_lock
from scripts import boot_recovery, bootstrap


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Task Scheduler script")
def test_boot_installer_has_valid_powershell_syntax() -> None:
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell unavailable")
    result = subprocess.run(
        [
            powershell, "-NoProfile", "-NonInteractive", "-Command",
            "$tokens=$null; $errors=$null; "
            "[System.Management.Automation.Language.Parser]::ParseFile("
            "(Join-Path $PWD.Path 'scripts/boot_recovery.ps1'),"
            "[ref]$tokens,[ref]$errors)|Out-Null; "
            "if($errors.Count){$errors|ForEach-Object {$_.Message};exit 1}",
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_start_lock_refuses_duplicate_before_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bootstrap, "ROOT", tmp_path)
    monkeypatch.setattr(bootstrap, "validate", Mock(side_effect=AssertionError("duplicate validation")))
    with exclusive_file_lock(tmp_path / ".agent_state" / "supervisor-launch.lock"):
        assert bootstrap.main(["--start"]) == 18


def test_waits_for_required_adapter_before_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    dns = Mock(return_value=[object()])
    monkeypatch.setattr(boot_recovery.socket, "getaddrinfo", dns)
    monkeypatch.setattr(boot_recovery.psutil, "net_if_stats", lambda: {
        "throne-tun": SimpleNamespace(isup=False),
    })
    assert boot_recovery.network_readiness("throne-tun") == "waiting_adapter"
    dns.assert_not_called()
    monkeypatch.setattr(boot_recovery.psutil, "net_if_stats", lambda: {
        "Throne-TUN": SimpleNamespace(isup=True),
    })
    assert boot_recovery.network_readiness("throne-tun") == "ready"
    dns.assert_called_once()


def test_dns_failure_is_not_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(boot_recovery.socket, "getaddrinfo", Mock(side_effect=OSError("DNS failed")))
    assert boot_recovery.network_readiness(None) == "waiting_dns"


def test_recovery_waits_then_launches_exactly_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(boot_recovery, "panel_active", lambda: False)
    readiness = iter(["waiting_adapter", "waiting_dns", "ready"])
    monkeypatch.setattr(boot_recovery, "network_readiness", lambda adapter: next(readiness))
    sleeps: list[float] = []
    monkeypatch.setattr(boot_recovery.time, "sleep", sleeps.append)
    launch = Mock(return_value=130)
    monkeypatch.setattr(boot_recovery, "run_launcher", launch)
    assert boot_recovery.recover(tmp_path, "throne-tun", logging.getLogger("test")) == 0
    assert sleeps == [5, 10]
    launch.assert_called_once_with(tmp_path)


def test_running_panel_prevents_duplicate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(boot_recovery, "panel_active", lambda: True)
    launch = Mock(side_effect=AssertionError("duplicate launch"))
    monkeypatch.setattr(boot_recovery, "run_launcher", launch)
    assert boot_recovery.recover(tmp_path, "throne-tun", logging.getLogger("test")) == 0
    launch.assert_not_called()
