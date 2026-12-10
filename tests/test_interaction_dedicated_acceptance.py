from __future__ import annotations

from pathlib import Path

import pytest

from scripts.interaction_dedicated_acceptance import EXPECTED_TESTS, check_junit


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
