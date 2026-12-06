"""Exercise the native launcher's retry loop with an isolated bootstrap substitute."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.mark.parametrize("first_exit,overrides,automatic", [
    (0, None, False), (7, ("5", "2"), True), (13, None, False), (130, None, False), (18, None, True),
])
def test_launcher_handles_retry_and_terminal_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_exit: int,
    overrides: tuple[str, str] | None, automatic: bool,
) -> None:
    monkeypatch.delenv("MCP_START_VALIDATE_ONLY", raising=False)
    monkeypatch.setenv("MCP_AUTOMATIC_START", "1" if automatic else "0")
    for name in ("MCP_MAX_RUNNING_JOBS", "MCP_MAX_RUNNING_ANALYZERS"):
        monkeypatch.delenv(name, raising=False)
    if overrides:
        monkeypatch.setenv("MCP_MAX_RUNNING_JOBS", overrides[0])
        monkeypatch.setenv("MCP_MAX_RUNNING_ANALYZERS", overrides[1])
    project = tmp_path / "project with spaces"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    launcher = project / ("START_MCP.bat" if os.name == "nt" else "start_mcp.sh")
    shutil.copyfile(Path(__file__).resolve().parents[1] / launcher.name, launcher)
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", str(project / ".venv")],
        check=True,
        capture_output=True,
        timeout=40,
    )
    (scripts / "__init__.py").write_text("", encoding="utf-8")
    (scripts / "bootstrap.py").write_text(
        "import os,sys\n"
        "from pathlib import Path\n"
        "if '--start' not in sys.argv: raise SystemExit(99)\n"
        "with Path('scripts/capacity.txt').open('a', encoding='utf-8') as stream:\n"
        "    stream.write(os.getenv('MCP_MAX_RUNNING_JOBS','missing')+' '+os.getenv('MCP_MAX_RUNNING_ANALYZERS','missing')+'\\n')\n"
        "with Path('scripts/intent.txt').open('a', encoding='utf-8') as stream:\n"
        "    stream.write(('manual' if '--manual-start' in sys.argv else 'auto')+'\\n')\n"
        "marker = Path('scripts/attempts.txt')\n"
        "if marker.exists():\n"
        "    with marker.open('a', encoding='utf-8') as stream: stream.write('second\\n')\n"
        "    raise SystemExit(130)\n"
        f"marker.write_text('first\\n', encoding='utf-8'); raise SystemExit({first_exit})\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    result = subprocess.run(
        # Hardened Windows shells set NoDefaultCurrentDirectoryInExePath, so
        # cmd.exe will not resolve a bare batch name from the working directory.
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(launcher)] if os.name == "nt" else ["sh", str(launcher)],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=60,
    )
    attempts = (scripts / "attempts.txt").read_text().splitlines()
    capacities = (scripts / "capacity.txt").read_text().splitlines()
    assert capacities == [" ".join(overrides or ("8", "4"))] * len(attempts)
    intents = (scripts / "intent.txt").read_text().splitlines()
    assert intents == ["auto" if automatic else "manual"] + ["auto"] * (len(attempts) - 1)
    if first_exit in (13, 130, 18):
        assert result.returncode == first_exit, result.stdout + result.stderr
        assert attempts == ["first"]
        assert "Restarting" not in result.stdout
        return
    assert result.returncode == 130, result.stdout + result.stderr
    assert attempts == ["first", "second"]
    assert f"MCP exited with code {first_exit}" in result.stdout
    assert time.monotonic() - started >= 5


@pytest.mark.skipif(os.name != "nt", reason="PowerShell bootstrap")
@pytest.mark.parametrize("start,expected_args,exit_code", [
    (False, [], 0),
    (True, ["--start"], 17),
])
def test_powershell_bootstrap_delegates_to_python_module(
    tmp_path: Path, start: bool, expected_args: list[str], exit_code: int,
) -> None:
    project = tmp_path / "bootstrap project"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts/bootstrap.ps1", scripts / "bootstrap.ps1")
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", str(project / ".venv")],
        check=True,
        capture_output=True,
        timeout=40,
    )
    (scripts / "bootstrap.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "Path('bootstrap-args').write_text(' '.join(sys.argv[1:]))\n"
        f"raise SystemExit({exit_code})\n",
        encoding="utf-8",
    )
    command = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(scripts / "bootstrap.ps1"),
    ]
    if start:
        command.append("-Start")
    result = subprocess.run(command, cwd=project, capture_output=True, text=True, timeout=60)
    assert result.returncode == exit_code, result.stdout + result.stderr
    assert (project / "bootstrap-args").read_text(encoding="utf-8").split() == expected_args
