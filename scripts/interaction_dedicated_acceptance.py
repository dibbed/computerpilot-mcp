"""Qualify native input on an explicitly dedicated interactive Windows host.

Explorer provisioning is hosted-VM only. Foreground can also run on an
operator-provisioned disposable medium-integrity host. Never run on a personal
session. This runner cannot certify external accounts or release acceptance.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

EXPECTED_TESTS = 27
ROOT = Path(__file__).resolve().parents[1]
FOREGROUND_FILES = (
    "tests/test_interaction_physical_native.py",
    "tests/test_interaction_window_drag_native.py",
)


def foreground_nodeids() -> set[str]:
    physical, windows = FOREGROUND_FILES
    return {
        *(f"{physical}::test_real_owned_physical_edit[{verb}-r{repeat}]"
          for verb in ("type", "paste", "backspace", "undo", "click") for repeat in range(1, 4)),
        *(f"{windows}::test_owned_window_switch_and_stale_foreground_denial[{case}-r{repeat}]"
          for case in ("switch", "focus-steal") for repeat in range(1, 4)),
        *(f"{windows}::test_owned_native_drag_exact_independent_effect[r{repeat}]" for repeat in range(1, 4)),
    }


def parse_foreground_collection(output: str) -> list[str]:
    nodes = [line.strip().replace("\\", "/") for line in output.splitlines()
             if line.strip().startswith("tests") and "::test_" in line]
    if len(nodes) != 24 or set(nodes) != foreground_nodeids():
        raise ValueError("Foreground collection differs from the 24 exact fixture identities")
    return nodes


def validate_host_mode(hosted: bool, dedicated: bool, suite: str, env: dict[str, str], platform: str) -> Path:
    if platform != "win32" or not __debug__ or hosted == dedicated:
        raise RuntimeError("Explicit dedicated Windows qualification mode required")
    if hosted:
        if env.get("GITHUB_ACTIONS") != "true" or env.get("RUNNER_ENVIRONMENT") != "github-hosted":
            raise RuntimeError("Disposable hosted Windows session is required")
        return Path(env["RUNNER_TEMP"]).resolve()
    if suite != "foreground":
        raise RuntimeError("Explorer provisioning is limited to disposable hosted Windows VMs")
    return Path(tempfile.gettempdir()).resolve()


def run_foreground(output: Path, env: dict[str, str]) -> None:
    from core.process_ownership import spawn_owned_process
    from scripts.interaction_acceptance import combine_junit

    base = [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q"]
    listing = subprocess.run([*base, "--collect-only", *FOREGROUND_FILES], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=60, check=True)
    nodes = parse_foreground_collection(listing.stdout)
    parts = output / "junit-parts"
    parts.mkdir()
    fixtures = output / "fixtures"
    fixtures.mkdir()
    # Separate diagnostic, not one of the 24 accepted foreground identities.
    # Run only on a disposable hosted VM and stop before any input on failure.
    if env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted":
        probe_xml = parts / "clipboard-probe.xml"
        with (parts / "clipboard-probe.log").open("xb") as log:
            probe = spawn_owned_process(
                [*base, "-s", "--tb=short", "tests/test_interaction_clipboard_native.py",
                 f"--basetemp={fixtures / 'clipboard-probe'}", f"--junitxml={probe_xml}"],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=0, require_native=True,
            )
            try:
                probe_code = probe.wait(timeout=120)
            finally:
                probe.close_ownership()
        if probe.poll() is None or probe_code != 0:
            raise RuntimeError("Independent clipboard lease diagnostic failed; no physical input dispatched")
        check_junit(probe_xml, 1)
        print("Independent clipboard lease diagnostic passed", flush=True)
    xmls = []
    for index, node in enumerate(nodes):
        xml = parts / f"{index:02d}.xml"
        receipt: dict[str, Any] = {
            "nodeid": node, "exit_code": None, "cleanup_complete": False,
            "verdict": "failed", "reason": "launch",
        }
        try:
            with (parts / f"{index:02d}.log").open("xb") as log:
                proc = spawn_owned_process(
                    [*base, "--tb=short", node, f"--basetemp={fixtures / str(index)}", f"--junitxml={xml}"],
                    cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=0, require_native=True,
                )
                try:
                    receipt["reason"] = "wait"
                    code = proc.wait(timeout=120)
                    receipt["exit_code"] = code
                finally:
                    proc.close_ownership()
                    receipt["cleanup_complete"] = proc.poll() is not None
            receipt["reason"] = "process_result"
            if not receipt["cleanup_complete"] or code != 0:
                raise RuntimeError("Foreground trial failed or owned cleanup is incomplete; stop without retry")
            # A skip or uncertain fixture cannot be treated as success. Do not
            # run another physical trial after an unresolved result.
            receipt["reason"] = "junit_validation"
            check_junit(xml, 1)
            case, = ET.parse(xml).getroot().findall(".//testcase")
            file, name = node.split("::", 1)
            if case.get("classname") != file[:-3].replace("/", ".") or case.get("name") != name:
                raise ValueError("Foreground trial evidence identity mismatch")
            xmls.append(xml)
            receipt.update(verdict="passed", reason="complete")
            print(f"Verified independent foreground trial {index + 1}/24", flush=True)
        finally:
            # Preserve a bounded, machine-readable receipt even if a failed
            # trial never emits JUnit. The raw fixture log/XML are separate.
            (parts / f"{index:02d}.result.json").write_text(json.dumps(receipt), encoding="utf-8")
            if receipt["verdict"] != "passed":
                print(f"Foreground trial stopped: {json.dumps(receipt)}", flush=True)
    combine_junit(xmls, output / "junit.xml")


def check_junit(path: Path, expected_tests: int = EXPECTED_TESTS) -> dict[str, int]:
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Missing or oversized dedicated fixture result")
    suite = ET.parse(path).getroot().find("testsuite")
    if suite is None:
        raise ValueError("Missing dedicated fixture test suite")
    counts = {key: int(suite.get(key, "-1")) for key in ("tests", "failures", "errors", "skipped")}
    if counts != {"tests": expected_tests, "failures": 0, "errors": 0, "skipped": 0}:
        raise ValueError(f"Dedicated fixture suite did not pass without skips: {counts}")
    cases = suite.findall("testcase")
    if len(cases) != expected_tests or len({(c.get("classname"), c.get("name")) for c in cases}) != expected_tests:
        raise ValueError("Dedicated fixture results are missing or duplicated")
    if any(not math.isfinite(float(c.get("time", "inf"))) or not 0 <= float(c.get("time", "inf")) <= 60
           or any(c.find(tag) is not None for tag in ("failure", "error", "skipped")) for c in cases):
        raise ValueError("A dedicated fixture test exceeded its acceptance deadline")
    return counts


def _new_windows(windows: Any, before: set[int], root: Path) -> list[int]:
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


def prepare_explorer(output: Path, repeat: int) -> Any:
    import psutil
    import win32process

    from core.interaction.models import DesktopAttach, ExplorerAttach
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_explorer import observe_explorer, with_shell_windows

    root = output / f"cp-explorer-fixture-{repeat}-{uuid.uuid4().hex}"
    root.mkdir()
    (root / f"cp-explorer-fixture-{repeat}.txt").write_bytes(f"ComputerPilot Explorer fixture {repeat}".encode())
    (root / f"cp-explorer-decoy-{repeat}.txt").write_bytes(f"ComputerPilot Explorer decoy {repeat}".encode())
    root = root.resolve(strict=True)
    def existing(windows: Any) -> set[int]:
        count = int(windows.Count)
        if not 0 <= count <= 128:
            raise RuntimeError("Shell window inventory exceeds qualification budget")
        return {int(window.HWND) for i in range(count) if (window := windows.Item(i)) is not None}

    before = with_shell_windows(existing)
    # The disposable Windows VM owns all synthetic fixture state. Explorer
    # delegates to its shell process, so never claim process ownership.
    subprocess.Popen([str(Path(os.environ["WINDIR"]) / "explorer.exe"), "/n,", str(root)])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        matches = with_shell_windows(lambda windows: _new_windows(windows, before, root))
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


def close_explorer_fixture(scope: Any) -> None:
    """Close only the exact synthetic shell window created by this hosted trial."""
    import psutil
    import win32gui
    import win32process

    from scripts.interaction_hosted_foreground import require_hosted_runner
    from tools.desktop.interaction_explorer import with_shell_windows

    require_hosted_runner()
    root = Path(scope.test_root)
    temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    # pytest uses a separate temp root outside the checkout; require the
    # actual hosted runner's temp tree, exact fixture prefix and HWND/PID.
    if not root.name.startswith("cp-explorer-fixture-") or not root.resolve(strict=True).is_relative_to(temp):
        raise RuntimeError("Explorer fixture cleanup outside reviewed runner storage")
    hwnd = scope.window.handle
    def close(windows: Any) -> None:
        count = int(windows.Count)
        if not 0 <= count <= 128:
            raise RuntimeError("Shell cleanup inventory exceeded budget")
        matches = [window for i in range(count) if (window := windows.Item(i)) is not None and int(window.HWND) == hwnd]
        if len(matches) != 1:
            raise RuntimeError("Exact Explorer fixture window not found for cleanup")
        window = matches[0]
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if (pid != scope.window.pid or abs(psutil.Process(pid).create_time()-scope.window.process_created) >= .02
                or os.path.normcase(str(window.Document.Folder.Self.Path)) != os.path.normcase(str(root))):
            raise RuntimeError("Explorer fixture identity changed; refusing cleanup")
        window.Quit()
    with_shell_windows(close)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not win32gui.IsWindow(hwnd):
            return
        time.sleep(.1)
    raise RuntimeError("Exact Explorer fixture window did not close")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dedicated-github-hosted-windows", action="store_true")
    mode.add_argument("--dedicated-windows-host", action="store_true",
                      help="Explicit consent: disposable ordinary interactive Windows test host only")
    parser.add_argument("--source-sha", help="Exact reviewed source SHA; required on operator-dedicated hosts")
    parser.add_argument("--suite", choices=("foreground", "explorer"), required=True)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runner_temp = validate_host_mode(args.dedicated_github_hosted_windows, args.dedicated_windows_host,
                                     args.suite, dict(os.environ), sys.platform)
    output = args.output.resolve()
    if output == runner_temp or not output.is_relative_to(runner_temp) or output.is_relative_to(ROOT):
        raise ValueError("Dedicated fixture output must be new temporary storage outside the checkout")
    from scripts.interaction_acceptance import fingerprint
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_physical import require_default_desktop

    source = fingerprint()
    expected_sha = args.source_sha or os.getenv("CP_SOAK_SHA")
    if (args.dedicated_windows_host and args.source_sha is None) or (expected_sha and expected_sha != source["head"]):
        raise RuntimeError("Reviewed qualification source SHA mismatch")
    if not source["clean"] or windows_session_id(os.getpid()) == 0:
        raise RuntimeError("Clean source and interactive Windows session required")
    require_default_desktop()
    if args.suite == "foreground":
        from scripts.interaction_hosted_foreground import require_medium_session

        require_medium_session(windows_session_id(os.getpid()))
    output.mkdir(parents=False, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_", "CP_TEST_", "CP_RUN_"))}
    env["CP_TEST_NATIVE_BACKEND"] = args.backend
    if args.suite == "explorer":
        scopes = [prepare_explorer(output, repeat) for repeat in range(1, 4)]
        scope_file = output / "explorer-scopes.json"
        scope_file.write_text(json.dumps([scope.model_dump(mode="json") for scope in scopes]), encoding="utf-8")
        env["CP_TEST_EXPLORER_SCOPE_FILE"] = str(scope_file)
        files = ["tests/test_interaction_explorer_native.py"]
        expected_tests = 3
        completed = subprocess.run([sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "--tb=short",
                                    *files, f"--basetemp={output / 'fixtures'}", f"--junitxml={output / 'junit.xml'}"],
                                   cwd=ROOT, env=env, timeout=1800, check=False)
        if completed.returncode:
            raise RuntimeError("Explorer fixture run failed")
    else:
        env["CP_RUN_PHYSICAL_INTERACTION"] = "1"
        expected_tests = 24
        run_foreground(output, env)
    junit = output / "junit.xml"
    if fingerprint() != source:
        raise RuntimeError("Dedicated fixture run failed or source changed")
    result = {"source": source, "backend": args.backend, "junit": check_junit(junit, expected_tests), "suite": args.suite,
              "scope": "dedicated_hosted_windows_fixture_suite" if args.dedicated_github_hosted_windows
              else "operator_dedicated_windows_fixture_suite", "formal_acceptance": False,
              "independent_processes": args.suite == "foreground",
              "limitations": ["Real Telegram and ChatGPT accounts not exercised.",
                              "Explorer attachment is non-owning; hosted VM teardown owns shell cleanup."]}
    (output / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
