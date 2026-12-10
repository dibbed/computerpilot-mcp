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
