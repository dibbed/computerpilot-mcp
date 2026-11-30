"""Startup cache invalidation and failed validation must fail closed."""

import asyncio
import json
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import executor
from core.platform import PlatformCapabilities
from scripts import doctor
from scripts.tunnel_runtime import TunnelRuntimeSelection


@pytest.mark.parametrize("hang", [False, True])
def test_timeout_does_not_wait_for_descendant_inherited_pipes(root: Path, hang: bool) -> None:
    from core.process_ownership import spawn_owned_process

    child_pid = root / "child.pid"
    finished = root / "finished"
    child = "import time; time.sleep(30)"
    command = (
        "import subprocess,sys,time;from pathlib import Path;"
        f"p=subprocess.Popen([sys.executable,'-c',{child!r}]);"
        f"Path({str(child_pid)!r}).write_text(str(p.pid));time.sleep({60 if hang else 0})"
    )
    harness = root / "timeout_probe.py"
    harness.write_text(
        "import sys,psutil;from pathlib import Path\n"
        f"sys.path.insert(0,{str(doctor.ROOT)!r})\n"
        "from scripts import doctor\n"
        "try:\n"
        # A Windows venv launcher can spend more than one second starting the
        # nested Python process under load. Keep the bound well below the 30s child sleep.
        f" doctor._run(Path({str(root)!r}),'MCP filesystem and terminal smoke',[sys.executable,'-c',{command!r}],timeout=5)\n"
        "except RuntimeError:\n"
        " outcome='timed out'\n"
        "else:\n"
        " outcome='passed'\n"
        "try:\n"
        f" child=psutil.Process(int(Path({str(child_pid)!r}).read_text()))\n"
        " assert not child.is_running() or child.status()==psutil.STATUS_ZOMBIE\n"
        "except psutil.NoSuchProcess:\n"
        " pass\n"
        f"Path({str(finished)!r}).write_text(outcome)\n",
        encoding="utf-8",
    )
    process = spawn_owned_process(
        [sys.executable, str(harness)], cwd=root, env=None, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0, require_native=True,
    )
    try:
        try:
            assert process.wait(timeout=12) == 0
        except subprocess.TimeoutExpired:
            pytest.fail("Doctor timeout waited for inherited descendant pipes")
    finally:
        process.close_ownership()
    assert child_pid.is_file(), "Fixture never reached descendant dispatch"
    assert finished.read_text() == ("timed out" if hang else "passed")


def test_run_announces_active_check_before_dispatch(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[bool] = []

    def run(*args: object, **kwargs: object) -> dict[str, object]:
        assert "RUN MCP filesystem and terminal smoke" in capsys.readouterr().out
        assert kwargs["require_native"] is True
        assert kwargs["stdout_limit"] == kwargs["stderr_limit"] == 0
        calls.append(True)
        return {"ok": True, "exit_code": 0, "timed_out": False, "capture_complete": True}

    monkeypatch.setattr(executor, "run_bounded", run)
    doctor._run(root, "MCP filesystem and terminal smoke", [sys.executable, "-c", "pass"])
    assert calls == [True]
    assert "PASS MCP filesystem and terminal smoke" in capsys.readouterr().out


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(doctor.sysconfig, "get_paths", lambda: {"purelib": str(tmp_path / "site")})
    monkeypatch.setenv("TUNNEL_CLIENT_PROFILE_DIR", str(tmp_path / "profiles"))
    for name in ("main.py", "requirements.txt", "requirements-browser.txt", "pyproject.toml", "core/config.py",
                 "tools/example.py", "scripts/bootstrap.ps1", "local_pc_mcp.py", "START_MCP.bat", "start_mcp.sh",
                 "profiles/demo.yaml", "site/example.dist-info/METADATA"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("original", encoding="utf-8")
    (tmp_path / "start_mcp.sh").chmod(0o755)
    return tmp_path


@pytest.mark.parametrize("name", ["main.py", "requirements.txt", "requirements-browser.txt", "pyproject.toml",
                                      "core/config.py", "tools/example.py", "scripts/bootstrap.ps1", "local_pc_mcp.py",
                                      "profiles/demo.yaml", "site/example.dist-info/METADATA"])
def test_fingerprint_invalidates_same_size_edits(root: Path, name: str) -> None:
    before = doctor.fingerprint(root, "tunnel", "demo")
    (root / name).write_text("modified", encoding="utf-8")
    assert doctor.fingerprint(root, "tunnel", "demo") != before


def test_success_cache_contains_no_secrets(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "private-credential")
    monkeypatch.setattr(doctor, "validate", lambda *args: None)
    doctor.doctor(root, "tunnel", "demo")
    assert doctor.cache_matches(root, doctor.fingerprint(root, "tunnel", "demo"))
    record = (root / ".agent_state/startup-validation.json").read_text()
    assert "private-credential" not in record
    assert set(json.loads(record)) == {"version", "fingerprint", "ok"}
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "new-credential")
    assert not doctor.cache_matches(root, doctor.fingerprint(root, "tunnel", "demo"))


def test_failure_removes_previous_success(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "validate", lambda *args: None)
    doctor.doctor(root, "local-http", "demo")

    def fail(*args: object) -> None:
        raise RuntimeError("pip check failed")

    monkeypatch.setattr(doctor, "validate", fail)
    with pytest.raises(RuntimeError, match="pip check"):
        doctor.doctor(root, "local-http", "demo")
    assert not doctor.cache_matches(root, doctor.fingerprint(root, "local-http", "demo"))


def test_change_during_doctor_not_cached(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "validate", lambda *args: (root / "main.py").write_text("changed"))
    with pytest.raises(RuntimeError, match="changed during"):
        doctor.doctor(root, "local-http", "demo")
    assert not (root / ".agent_state/startup-validation.json").exists()


def _platform_caps(**overrides: object) -> PlatformCapabilities:
    values: dict[str, object] = {
        "system": "linux",
        "architecture": "amd64",
        "process_tree_ownership": True,
        "desktop_screenshot": False,
        "desktop_input": False,
        "semantic_ui": False,
        "system_services": True,
        "installed_software": True,
        "powershell": False,
        "posix_shell": True,
        "secure_tunnel": True,
        "browser": False,
    }
    values.update(overrides)
    return PlatformCapabilities(**values)  # type: ignore[arg-type]


def test_platform_diagnostics_validates_launcher_and_lock(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "detect_capabilities", lambda: _platform_caps())
    result = doctor.platform_diagnostics(root)
    assert result["platform"] == "linux-amd64"
    assert result["launcher"] == "start_mcp.sh"
    assert result["process_tree_ownership"] is True
    assert not (root / ".agent_state/doctor-platform.lock").exists()


def test_platform_diagnostics_fails_without_process_ownership(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        doctor,
        "detect_capabilities",
        lambda: _platform_caps(process_tree_ownership=False),
    )
    with pytest.raises(RuntimeError, match="Process-tree ownership"):
        doctor.platform_diagnostics(root)


def test_full_validation_includes_smoke_and_tunnel(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(doctor, "_run", lambda root, label, command, timeout=120: calls.append(command))
    monkeypatch.setattr(
        doctor,
        "current_runtime",
        lambda root: TunnelRuntimeSelection(
            path=root / "tunnel-client.exe",
            version="0.0.14",
            source="test",
            platform_key="windows-amd64",
        ),
    )
    monkeypatch.setattr(
        doctor,
        "search_backend_diagnostics",
        lambda: {"content_search_backend": "ripgrep", "ripgrep_path": "rg.exe", "ripgrep_version": "ripgrep 14.1.0"},
    )
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: object())
    doctor.validate(root, "tunnel", "demo", browser=True)
    assert any(command[-2:] == ["pip", "check"] for command in calls)
    assert any("scripts.health_check" in command for command in calls)
    assert any(command[-3:] == ["--profile", "demo", "--json"] for command in calls)
    assert any(command[-1] == "import playwright.async_api" for command in calls)
    assert any("chromium.launch" in " ".join(command) for command in calls)


def test_full_doctor_names_optional_checks_without_launching_them(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(doctor, "_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(doctor, "search_backend_diagnostics", lambda: {})
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    doctor.validate(root, "local-http", "")
    output = capsys.readouterr().out
    assert "SKIP Playwright package import (package unavailable)" in output
    assert "SKIP Chromium launch (use --browser)" in output
    assert "SKIP Codebase Memory MCP connection (use --codebase-memory)" in output
    assert "SKIP Codebase Memory Git watcher (use --codebase-memory)" in output


def test_codebase_memory_reports_missing_executable_separately(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(doctor, "_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(doctor, "search_backend_diagnostics", lambda: {})
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    actual_which = doctor.shutil.which
    # Only hide the optional extension: hiding 'sh' breaks POSIX platform preflight.
    monkeypatch.setattr(
        doctor.shutil, "which",
        lambda name: None if name == "codebase-memory-mcp" else actual_which(name),
    )
    doctor.validate(root, "local-http", "", codebase_memory=True)
    output = capsys.readouterr().out
    assert "SKIP Codebase Memory MCP connection (codebase-memory-mcp unavailable on PATH)" in output
    assert "SKIP Codebase Memory Git watcher (MCP connection unavailable)" in output


@pytest.mark.parametrize("git_failure", [False, True])
def test_codebase_memory_reports_git_failure_separately_from_connection(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], git_failure: bool,
) -> None:
    commands: list[list[str]] = []

    async def initialize() -> None:
        commands.append(["mcp", "initialize"])

    def run_git(command: list[str], *_: object) -> None:
        commands.append(command)
        if git_failure:
            raise subprocess.CalledProcessError(2, ["git", "private-setup-output"])

    async def call_tool(name: str, arguments: object) -> SimpleNamespace:
        if name == "index_repository":
            return SimpleNamespace(is_error=False, structured_content={"status": "indexed", "project": "fixture"})
        assert name == "index_status"
        return SimpleNamespace(is_error=False, structured_content={"status": "ready", "watch": {"watched": False}})

    @asynccontextmanager
    async def transport(*args: object, **kwargs: object) -> AsyncIterator[tuple[None, None]]:
        yield None, None

    @asynccontextmanager
    async def client_session(*args: object) -> AsyncIterator[SimpleNamespace]:
        yield SimpleNamespace(initialize=initialize, call_tool=call_tool)

    monkeypatch.setattr(doctor, "_probe_process", run_git)
    monkeypatch.setattr("core.extensions.transport.bounded_stdio_transport", transport)
    monkeypatch.setattr("mcp.ClientSession", client_session)
    phase = "fixture setup" if git_failure else "registration"
    with pytest.raises(RuntimeError, match=f"Codebase Memory Git watcher {phase}") as error:
        asyncio.run(doctor._probe_codebase_memory_session("cbm", root, {}, "git"))

    output = capsys.readouterr().out
    assert commands[0] == ["mcp", "initialize"]
    assert "PASS Codebase Memory MCP connection" in output
    assert "PASS Codebase Memory Git watcher" not in output
    assert [command[-1] for command in commands if "commit" in command] == (
        [] if git_failure else ["doctor_original_symbol"]
    )
    assert "private-setup-output" not in str(error.value)


def test_codebase_memory_preserves_probe_failure_when_daemon_cleanup_fails(
    root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run_probe(*_: object) -> None:
        raise RuntimeError("Codebase Memory Git watcher registration: RuntimeError")

    def run_process(
        command: list[str], *_: object, read_stdout: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        if read_stdout:
            return subprocess.CompletedProcess(command, 0, stdout=b"codebase-memory-mcp 0.12.1\n")
        assert command[-2:] == ["daemon", "stop"]
        raise OSError("private-cleanup-output")

    monkeypatch.setattr(doctor.Path, "home", lambda: root)
    monkeypatch.setattr(doctor.shutil, "which", lambda name: name)
    monkeypatch.setattr(doctor, "_probe_codebase_memory_session", run_probe)
    monkeypatch.setattr(doctor, "_probe_process", run_process)
    with pytest.raises(RuntimeError, match="Codebase Memory Git watcher registration") as error:
        doctor.codebase_memory_diagnostics()
    assert "Codebase Memory isolated daemon cleanup: OSError" in str(error.value)
    assert "private-cleanup-output" not in str(error.value)


def test_search_backend_diagnostics_reports_python_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert doctor.search_backend_diagnostics() == {
        "content_search_backend": "python",
        "ripgrep_path": None,
        "ripgrep_version": None,
    }


def test_search_backend_diagnostics_reports_ripgrep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: r"C:\\Tools\\rg.exe")
    monkeypatch.setattr(
        executor,
        "run_bounded",
        lambda *args, **kwargs: {"ok": True, "exit_code": 0, "capture_complete": True, "timed_out": False,
                                 "stdout": {"text": "ripgrep 14.1.0\nfeatures", "truncated": False}},
    )
    assert doctor.search_backend_diagnostics() == {
        "content_search_backend": "ripgrep",
        "ripgrep_path": r"C:\\Tools\\rg.exe",
        "ripgrep_version": "ripgrep 14.1.0",
    }

def test_subprocess_failure_redacts_output(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executor, "run_bounded", lambda *args, **kwargs: {
        "ok": False, "exit_code": 7, "capture_complete": True, "timed_out": False, "stdout": "secret", "stderr": "secret",
    })
    with pytest.raises(RuntimeError, match="exit 7") as error:
        doctor._run(root, "Tunnel", ["fake"])
    assert "secret" not in str(error.value)


def test_native_cleanup_failure_never_passes_or_echoes_payload(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import traceback

    def denied(*args: object, **kwargs: object) -> object:
        raise RuntimeError("secret-canary")

    monkeypatch.setattr(executor, "run_bounded", denied)
    with pytest.raises(RuntimeError) as error:
        doctor._run(root, "MCP filesystem and terminal smoke", ["fixture"])
    assert "secret-canary" not in "".join(traceback.format_exception(error.value))
    assert "PASS" not in capsys.readouterr().out


def test_cache_probe_never_runs_full_validation(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "ROOT", root)
    monkeypatch.setattr(doctor, "validate", lambda *args: pytest.fail("full validation on fast check"))
    monkeypatch.setattr(doctor.sys, "argv", ["doctor", "--check", "--mode", "local-http"])
    assert doctor.main() == 2
    cache = root / ".agent_state/startup-validation.json"
    cache.parent.mkdir()
    cache.write_text(json.dumps({"version": 1, "fingerprint": doctor.fingerprint(root, "local-http", ""), "ok": True}))
    assert doctor.main() == 0


def test_interpreter_and_profile_invalidate(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    initial = doctor.fingerprint(root, "tunnel", "demo")
    assert doctor.fingerprint(root, "tunnel", "other") != initial
    monkeypatch.setattr(doctor.sys, "version", "different Python version")
    assert doctor.fingerprint(root, "tunnel", "demo") != initial


@pytest.mark.parametrize("contents", ["broken", "null", '{"ok": false}', '{"ok": true}'])
def test_corrupt_or_incomplete_cache_is_miss(root: Path, contents: str) -> None:
    cache = root / ".agent_state/startup-validation.json"
    cache.parent.mkdir()
    cache.write_text(contents)
    assert not doctor.cache_matches(root, doctor.fingerprint(root, "local-http", "demo"))


def test_doctor_main_loads_secret_with_utf8_bom(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTROL_PLANE_API_KEY", raising=False)
    monkeypatch.setattr(doctor, "ROOT", root)
    secret = root / ".secrets" / "control_plane_api_key.txt"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_bytes(b"\xef\xbb\xbfsecret-from-doctor-bom\r\n")
    selection = TunnelRuntimeSelection(root / "tunnel-client.exe", "0.0.14", "test", "windows-amd64")
    monkeypatch.setattr(doctor, "current_runtime", lambda r: selection)
    monkeypatch.setattr(doctor, "detect_profile", lambda: "demo")
    monkeypatch.setattr(doctor, "doctor", lambda *args: None)
    monkeypatch.setattr(doctor.sys, "argv", ["doctor", "--mode", "tunnel", "--profile", "demo"])
    assert doctor.main() == 0
    assert doctor.os.environ["CONTROL_PLANE_API_KEY"] == "secret-from-doctor-bom"


def test_doctor_main_loads_secret_with_utf16_and_quotes(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTROL_PLANE_API_KEY", raising=False)
    monkeypatch.setattr(doctor, "ROOT", root)
    secret = root / ".secrets" / "control_plane_api_key.txt"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_bytes("'secret-from-doctor-utf16'".encode("utf-16"))
    selection = TunnelRuntimeSelection(root / "tunnel-client.exe", "0.0.14", "test", "windows-amd64")
    monkeypatch.setattr(doctor, "current_runtime", lambda r: selection)
    monkeypatch.setattr(doctor, "detect_profile", lambda: "demo")
    monkeypatch.setattr(doctor, "doctor", lambda *args: None)
    monkeypatch.setattr(doctor.sys, "argv", ["doctor", "--mode", "tunnel", "--profile", "demo"])
    assert doctor.main() == 0
    assert doctor.os.environ["CONTROL_PLANE_API_KEY"] == "secret-from-doctor-utf16"


def test_native_release_manifest_invalidates_startup_fingerprint(root: Path) -> None:
    from core.config import SETTINGS

    manifest = root / "RELEASE-MANIFEST.json"
    before = doctor.fingerprint(root, "local-http", "demo")
    manifest.write_text(json.dumps({
        "schema_version": 1, "project": "computerpilot-mcp", "version": SETTINGS.version,
        "source_commit": "a" * 40, "target": "windows-amd64",
    }), encoding="utf-8")
    assert doctor.fingerprint(root, "local-http", "demo") != before
