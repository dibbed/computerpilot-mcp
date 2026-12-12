from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.interaction_acceptance import MANIFEST, expected_development_trials, parse_collection


def test_collection_requires_exact_manifest_subset_and_repetitions() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    expected = expected_development_trials(manifest)
    assert len(expected) == 159
    assert len({case for case, _ in expected}) == 53
    lines = [f"tests/test_interaction_acceptance_trials.py::test_independent_trial[{case}-{repeat}]"
             for case, repeat in sorted(expected)]
    output = "\n".join(lines)
    assert len(parse_collection(output, manifest)) == 159
    for invalid in ("\n".join(lines[:-1]), output + "\n" + lines[0],
                    output + "\ntests/test_interaction_acceptance_trials.py::test_independent_trial[desktop-explorer-1]"):
        with pytest.raises(ValueError):
            parse_collection(invalid, manifest)


def test_combined_junit_cannot_hide_missing_or_failed_trials(tmp_path: Path) -> None:
    from scripts.interaction_acceptance import combine_junit

    root = tmp_path / "parts"
    root.mkdir()
    for i, failed in enumerate((0, 1)):
        (root / f"{i}.xml").write_text(
            f'<testsuites><testsuite tests="1" failures="{failed}" errors="0" skipped="0">'
            f'<testcase classname="fixture" name="trial-{i}">'
            + ("<failure/>" if failed else "") + "</testcase></testsuite></testsuites>", encoding="utf-8")
    output = tmp_path / "junit.xml"
    assert combine_junit(sorted(root.glob("*.xml")), output) == {"tests": 2, "failures": 1, "errors": 0, "skipped": 0}
    with pytest.raises(ValueError):
        combine_junit([root / "0.xml", root / "0.xml"], tmp_path / "duplicate.xml")
