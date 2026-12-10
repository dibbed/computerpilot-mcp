"""Run dedicated native foreground tests only in a disposable hosted Windows VM.

Explorer fixtures use new exact test-folder HWNDs, never existing windows.
The hosted VM is discarded by CI. This runner cannot certify external accounts.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

EXPECTED_TESTS = 27


def check_junit(path: Path) -> dict[str, int]:
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Missing or oversized dedicated fixture result")
    suite = ET.parse(path).getroot().find("testsuite")
    if suite is None:
        raise ValueError("Missing dedicated fixture test suite")
    counts = {key: int(suite.get(key, "-1")) for key in ("tests", "failures", "errors", "skipped")}
    if counts != {"tests": EXPECTED_TESTS, "failures": 0, "errors": 0, "skipped": 0}:
        raise ValueError(f"Dedicated fixture suite did not pass without skips: {counts}")
    cases = suite.findall("testcase")
    if len(cases) != EXPECTED_TESTS or len({(c.get("classname"), c.get("name")) for c in cases}) != EXPECTED_TESTS:
        raise ValueError("Dedicated fixture results are missing or duplicated")
    if any(not math.isfinite(float(c.get("time", "inf"))) or not 0 <= float(c.get("time", "inf")) <= 60
           or any(c.find(tag) is not None for tag in ("failure", "error", "skipped")) for c in cases):
        raise ValueError("A dedicated fixture test exceeded its acceptance deadline")
    return counts


def _new_windows(shell: Any, before: set[int], root: Path) -> list[int]:
    windows = shell.Windows()
    count = int(windows.Count)
    if not 0 <= count <= 128:
        raise RuntimeError("Shell window inventory exceeds qualification budget")
    found = []
    for index in range(count):
        window = windows.Item(index)
        if window is None:
            continue
        hwnd = int(window.HWND)
        # Do not read other windows' paths or documents.
        if hwnd <= 0 or hwnd in before:
            continue
        if os.path.normcase(str(window.Document.Folder.Self.Path)) == os.path.normcase(str(root)):
            found.append(hwnd)
    return found


def prepare_explorer(shell: Any, output: Path, repeat: int) -> Any:
    import psutil
    import win32process

    from core.interaction.models import DesktopAttach, ExplorerAttach
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_explorer import observe_explorer

    root = output / f"cp-explorer-fixture-{repeat}-{uuid.uuid4().hex}"
    root.mkdir()
    (root / f"cp-explorer-fixture-{repeat}.txt").write_bytes(f"ComputerPilot Explorer fixture {repeat}".encode())
    (root / f"cp-explorer-decoy-{repeat}.txt").write_bytes(f"ComputerPilot Explorer decoy {repeat}".encode())
    root = root.resolve(strict=True)
    windows = shell.Windows()
    count = int(windows.Count)
    if not 0 <= count <= 128:
        raise RuntimeError("Shell window inventory exceeds qualification budget")
    before = {int(window.HWND) for i in range(count) if (window := windows.Item(i)) is not None}
    del windows
    # The disposable Windows VM owns all synthetic fixture state. Explorer
    # delegates to its shell process, so never claim process ownership.
    subprocess.Popen([str(Path(os.environ["WINDIR"]) / "explorer.exe"), "/n,", str(root)])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        matches = _new_windows(shell, before, root)
        if len(matches) > 1:
            raise RuntimeError("Ambiguous new Explorer fixture HWND")
        if matches:
            hwnd = matches[0]
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            scope = ExplorerAttach(window=DesktopAttach(pid=pid, handle=hwnd,
                                   process_created=psutil.Process(pid).create_time(),
                                   session_id=windows_session_id(pid)), test_root=str(root))
            observe_explorer(scope, 3)
            return scope
        time.sleep(.25)
    raise RuntimeError("A distinct Explorer fixture window did not appear")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dedicated-github-hosted-windows", action="store_true", required=True)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (sys.platform != "win32" or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or not __debug__):
        raise RuntimeError("Disposable hosted Windows session is required")
    output = args.output.resolve()
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    if output == runner_temp or not output.is_relative_to(runner_temp):
        raise ValueError("Dedicated fixture output must be new runner temporary storage")
    from scripts.interaction_acceptance import fingerprint
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_physical import require_default_desktop

    source = fingerprint()
    if not source["clean"] or windows_session_id(os.getpid()) == 0:
        raise RuntimeError("Clean source and interactive Windows session required")
    require_default_desktop()
    output.mkdir(parents=False, exist_ok=False)
    import pythoncom
    from win32com.client import Dispatch

    pythoncom.CoInitialize()
    try:
        shell = Dispatch("Shell.Application")
        try:
            scopes = [prepare_explorer(shell, output, repeat) for repeat in range(1, 4)]
        finally:
            del shell
    finally:
        pythoncom.CoUninitialize()
    # Do not close shared Explorer process/windows. The exact test windows
    # must stay alive for independent verification, then the ephemeral VM
    # itself is discarded. Engine attach cleanup is checked by the tests.
    scope_file = output / "explorer-scopes.json"
    scope_file.write_text(json.dumps([scope.model_dump(mode="json") for scope in scopes]), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_", "CP_TEST_", "CP_RUN_"))}
    env.update(CP_RUN_PHYSICAL_INTERACTION="1", CP_TEST_EXPLORER_SCOPE_FILE=str(scope_file),
               CP_TEST_NATIVE_BACKEND=args.backend)
    junit = output / "junit.xml"
    completed = subprocess.run([sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "--tb=short",
                                "tests/test_interaction_physical_native.py", "tests/test_interaction_window_drag_native.py",
                                "tests/test_interaction_explorer_native.py", f"--basetemp={output / 'fixtures'}",
                                f"--junitxml={junit}"], env=env, timeout=1800, check=False)
    if completed.returncode or fingerprint() != source:
        raise RuntimeError("Dedicated fixture run failed or source changed")
    result = {"source": source, "backend": args.backend, "junit": check_junit(junit),
              "scope": "dedicated_hosted_windows_fixture_suite", "formal_acceptance": False,
              "limitations": ["Real Telegram and ChatGPT accounts not exercised.",
                              "Explorer attachment is non-owning; hosted VM teardown owns shell cleanup."]}
    (output / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
