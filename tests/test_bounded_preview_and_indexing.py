from __future__ import annotations

import ast
import difflib
import random
from collections.abc import Iterator
from pathlib import Path

import pytest

from tools.filesystem import service
from tools.project.index import build_python_metadata


def test_diff_preview_preserves_unbounded_result_prefix(tmp_path: Path) -> None:
    rng = random.Random(42)
    choices = ["a\n", "b\r\n", "فارسی\n", "c", "\n"]
    path = tmp_path / "sample.txt"
    for _ in range(100):
        before = "".join(rng.choices(choices, k=rng.randrange(40)))
        after = "".join(rng.choices(choices, k=rng.randrange(40)))
        full = service.diff_summary(before, after, path)
        preview = "".join(
            difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                 fromfile=str(path), tofile=str(path), n=2)
        )
        assert full["preview"] == preview
        for limit in (0, 1, 20, len(preview), len(preview) + 1):
            assert service.diff_summary(before, after, path, limit) == {
                **full,
                "preview": preview[:limit],
                "preview_truncated": len(preview) > limit,
            }


def test_bounded_diff_stops_after_preview_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unbounded(*args: object, **kwargs: object) -> Iterator[str]:
        yield "123456"
        raise AssertionError("bounded preview consumed unnecessary diff output")

    monkeypatch.setattr(service.difflib, "unified_diff", unbounded)
    result = service.diff_summary("old", "new", tmp_path / "file.txt", max_chars=3)
    assert result["preview"] == "123"
    assert result["preview_truncated"] is True
    assert result["added_lines"] == result["deleted_lines"] == result["hunks"] == 1


def test_identical_diff_does_not_construct_matcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        raise AssertionError("identical content should not construct a matcher")

    monkeypatch.setattr(service.difflib, "SequenceMatcher", unexpected)
    assert service.diff_summary("unchanged", "unchanged", tmp_path / "file.txt", 0) == {
        "added_lines": 0,
        "deleted_lines": 0,
        "hunks": 0,
        "preview": "",
        "preview_truncated": False,
    }


@pytest.mark.parametrize("sort_by", ["name", "size", "modified"])
def test_shallow_directory_page_matches_stable_full_sort(tmp_path: Path, sort_by: str) -> None:
    from typing import Literal, cast

    for index in range(160):
        (tmp_path / f"file-{index:03}.txt").write_bytes(b"x" * (index % 4))
    order = cast(Literal["name", "size", "modified"], sort_by)
    full = service.directory_listing(
        str(tmp_path), offset=0, limit=200, sort_by=order, pattern=None, include_hidden=True, scan_limit=200,
    )
    shallow = service.directory_listing(
        str(tmp_path), offset=2, limit=3, sort_by=order, pattern=None, include_hidden=True, scan_limit=200,
    )
    assert shallow["items"] == full["items"][2:5]
    assert shallow["total_count"] == full["total_count"]


def test_python_metadata_combines_import_and_reference_walk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "module.py"
    source.write_text("import os\nfrom pathlib import Path\ndef run():\n    return Path(os.getcwd())\n", encoding="utf-8")
    original = ast.walk
    walks = 0

    def counted(node: ast.AST) -> Iterator[ast.AST]:
        nonlocal walks
        walks += 1
        return original(node)

    monkeypatch.setattr(ast, "walk", counted)
    metadata = build_python_metadata(source)
    assert walks == 1
    assert [entry.line for entry in metadata.imports] == [1, 2]
    assert [call.name for call in metadata.calls] == ["Path", "os.getcwd"]
    assert {reference.name for reference in metadata.references} == {"Path", "os"}
