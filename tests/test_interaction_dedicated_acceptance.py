from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.interaction_dedicated_acceptance import (
    EXPECTED_TESTS,
    check_junit,
    foreground_nodeids,
    parse_foreground_collection,
    run_foreground,
    validate_host_mode,
)


@pytest.mark.parametrize("defect", ["none", "skip", "fail", "duplicate", "deadline", "missing"])
def test_dedicated_junit_requires_all_unique_passes(tmp_path: Path, defect: str) -> None:
    path = tmp_path / "junit.xml"
    rows = [f'<testcase classname="fixture" name="test-{i}" time="1"/>' for i in range(EXPECTED_TESTS)]
    if defect == "duplicate":
        rows[-1] = rows[0]
    elif defect == "deadline":
        rows[-1] = rows[-1].replace('time="1"', 'time="61"')
    elif defect == "missing":
        rows.pop()
    path.write_text(f'<testsuites><testsuite tests="{EXPECTED_TESTS}" failures="{int(defect == "fail")}" '
                    f'errors="0" skipped="{int(defect == "skip")}">{"".join(rows)}</testsuite></testsuites>')
    if defect == "none":
        assert check_junit(path)["tests"] == EXPECTED_TESTS
    else:
        with pytest.raises(ValueError):
            check_junit(path)

def test_split_suite_does_not_count_other_suite(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    rows = "".join(f'<testcase classname="explorer" name="test-{i}" time="1"/>' for i in range(3))
    path.write_text(f'<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0">{rows}</testsuite></testsuites>')
    assert check_junit(path, 3)["tests"] == 3
    with pytest.raises(ValueError):
        check_junit(path, 24)


def test_foreground_collection_exact_and_unique() -> None:
    nodes = sorted(foreground_nodeids())
    assert len(nodes) == 24
    assert parse_foreground_collection("\n".join(nodes)) == nodes
    for invalid in (nodes[:-1], [*nodes[:-1], nodes[0]], [*nodes, "tests/unknown.py::test_other"]):
        with pytest.raises(ValueError):
            parse_foreground_collection("\n".join(invalid))


def test_dedicated_mode_does_not_authorize_explorer_or_other_platform(tmp_path: Path) -> None:
    env = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_TEMP": str(tmp_path)}
    assert validate_host_mode(True, False, "explorer", env, "win32") == tmp_path.resolve()
    for hosted, dedicated, suite, platform in (
        (False, False, "foreground", "win32"), (True, True, "foreground", "win32"),
        (False, True, "explorer", "win32"), (False, True, "foreground", "linux"),
    ):
        with pytest.raises(RuntimeError):
            validate_host_mode(hosted, dedicated, suite, env, platform)
    with pytest.raises(RuntimeError):
        validate_host_mode(True, False, "foreground", {}, "win32")


def test_foreground_identity_matches_real_collection_without_gui() -> None:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MCP_", "COMPUTERPILOT_", "CP_TEST_", "CP_RUN_", "PYTEST_"))}
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "--collect-only",
         "tests/test_interaction_physical_native.py", "tests/test_interaction_window_drag_native.py"],
        cwd=root, env=env, capture_output=True, text=True, timeout=60, check=True,
    )
    assert set(parse_foreground_collection(result.stdout)) == foreground_nodeids()


def test_foreground_runner_stops_after_skip_and_drains_owned_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import process_ownership

    calls: list[str] = []
    nodes = sorted(foreground_nodeids())

    def collect(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="\n".join(nodes))

    class Process:
        def wait(self, timeout: float) -> int:
            assert timeout == 120
            calls.append("wait")
            return 0

        def poll(self) -> int:
            return 0

        def close_ownership(self) -> None:
            calls.append("closed")

    def spawn(command: list[str], **kwargs: Any) -> Process:
        assert kwargs["require_native"] is True
        calls.append("spawn")
        xml = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("--junitxml=")))
        xml.write_text('<testsuites><testsuite tests="1" failures="0" errors="0" skipped="1">'
                       '<testcase classname="fixture" name="skipped" time="1"><skipped/></testcase>'
                       '</testsuite></testsuites>', encoding="utf-8")
        return Process()

    monkeypatch.setattr(subprocess, "run", collect)
    monkeypatch.setattr(process_ownership, "spawn_owned_process", spawn)
    with pytest.raises(ValueError, match="without skips"):
        run_foreground(tmp_path, {})
    assert calls == ["spawn", "wait", "closed"]
    assert not (tmp_path / "junit.xml").exists()
    evidence = tmp_path / "junit-parts" / "00.result.json"
    assert evidence.is_file()
    import json

    result = json.loads(evidence.read_text(encoding="utf-8"))
    assert result["nodeid"] == nodes[0]
    assert result["exit_code"] == 0
    assert result["cleanup_complete"] is True
    assert result["verdict"] == "failed"
    assert result["reason"] == "junit_validation"


def test_failed_hosted_clipboard_probe_stops_before_physical_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import process_ownership

    calls: list[str] = []
    nodes = sorted(foreground_nodeids())
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="\n".join(nodes)))

    class FailedProbe:
        def wait(self, timeout: float) -> int:
            assert timeout == 120
            calls.append("wait")
            return 1

        def poll(self) -> int:
            return 1

        def close_ownership(self) -> None:
            calls.append("closed")

    def spawn(command: list[str], **kwargs: Any) -> FailedProbe:
        assert "tests/test_interaction_clipboard_native.py" in command
        assert kwargs["require_native"] is True
        calls.append("probe")
        return FailedProbe()

    monkeypatch.setattr(process_ownership, "spawn_owned_process", spawn)
    with pytest.raises(RuntimeError, match="no physical input dispatched"):
        run_foreground(tmp_path, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"})
    assert calls == ["probe", "wait", "closed"]
    assert not (tmp_path / "junit.xml").exists()
