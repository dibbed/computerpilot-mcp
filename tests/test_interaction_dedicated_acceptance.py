from __future__ import annotations

from pathlib import Path

import pytest

from scripts.interaction_dedicated_acceptance import (
    EXPECTED_TESTS,
    check_junit,
    foreground_nodeids,
    parse_foreground_collection,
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
