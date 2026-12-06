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


def test_panel_stop_blocks_legacy_automatic_launch_until_explicit_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from scripts import supervisor

    state = tmp_path / ".agent_state"
    state.mkdir()
    (state / "panel-stop.json").write_text(json.dumps({"boot_time": boot_recovery.psutil.boot_time()}))
    monkeypatch.setattr(bootstrap, "ROOT", tmp_path)
    validate = Mock(return_value=("local-http", None))
    monkeypatch.setattr(bootstrap, "validate", validate)
    monkeypatch.setattr(bootstrap, "_supervisor_args", lambda *_: [])
    launch = Mock(return_value=130)
    monkeypatch.setattr(supervisor, "main", launch)
    assert bootstrap.main(["--start"]) == 18
    validate.assert_not_called()
    launch.assert_not_called()
    with exclusive_file_lock(state / "supervisor-launch.lock"):
        assert bootstrap.main(["--start", "--manual-start"]) == 18
    assert (state / "panel-stop.json").exists()
    validate.side_effect = bootstrap.BootstrapError("fixture failure", 13)
    assert bootstrap.main(["--start", "--manual-start"]) == 13
    assert (state / "panel-stop.json").exists()
    validate.side_effect = None
    assert bootstrap.main(["--start", "--manual-start"]) == 130
    assert not (state / "panel-stop.json").exists()
    assert bootstrap.main(["--start"]) == 130
    assert launch.call_count == 2


def test_boot_recovery_respects_panel_stop_before_and_after_network_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    state = tmp_path / ".agent_state"
    state.mkdir()
    marker = state / "panel-stop.json"
    monkeypatch.setattr(boot_recovery, "panel_active", lambda: False)
    launch = Mock(return_value=130)
    monkeypatch.setattr(boot_recovery, "run_launcher", launch)

    def ready_after_stop(_adapter: str | None) -> str:
        marker.write_text(json.dumps({"boot_time": boot_recovery.psutil.boot_time()}))
        return "ready"

    monkeypatch.setattr(boot_recovery, "network_readiness", ready_after_stop)
    assert boot_recovery.recover(tmp_path, None, logging.getLogger("test")) == 0
    launch.assert_not_called()
    # Existing stop intent blocks without waiting for DNS.
    monkeypatch.setattr(boot_recovery, "network_readiness", Mock(side_effect=AssertionError("unexpected network probe")))
    assert boot_recovery.recover(tmp_path, None, logging.getLogger("test")) == 0
    # A new OS boot permits normal logon recovery.
    marker.write_text(json.dumps({"boot_time": boot_recovery.psutil.boot_time() - 86400}))
    monkeypatch.setattr(boot_recovery, "network_readiness", lambda _: "ready")
    assert boot_recovery.recover(tmp_path, None, logging.getLogger("test")) == 0
    launch.assert_called_once_with(tmp_path)


def test_boot_launcher_marks_automatic_origin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    call = Mock(return_value=18)
    monkeypatch.setattr(boot_recovery.subprocess, "call", call)
    assert boot_recovery.run_launcher(tmp_path) == 18
    assert call.call_args.kwargs["env"]["MCP_AUTOMATIC_START"] == "1"


def test_invalid_stop_intent_fails_closed(tmp_path: Path) -> None:
    from scripts.launch_intent import automatic_start_blocked, clear_panel_stop

    marker = tmp_path / "panel-stop.json"
    assert not automatic_start_blocked(tmp_path)
    for malformed in ("{", "[]", '{"boot_time":null}', '{"boot_time":"NaN"}'):
        marker.write_text(malformed, encoding="utf-8")
        assert automatic_start_blocked(tmp_path)
    clear_panel_stop(tmp_path)
    assert not automatic_start_blocked(tmp_path)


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
