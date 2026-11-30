from __future__ import annotations

import asyncio
import io
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from core.registry import create_server
from tools.filesystem import registry, service

ToolFunction = Callable[..., dict[str, Any]]


class ToolCapture:
    def __init__(self) -> None:
        self.functions: dict[str, ToolFunction] = {}

    def tool(self, **kwargs: Any) -> Callable[[ToolFunction], ToolFunction]:
        def decorate(function: ToolFunction) -> ToolFunction:
            self.functions[function.__name__] = function
            return function

        return decorate


def test_streaming_name_search_stops_after_limit_plus_one_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    yielded: list[int] = []

    def fake_iter(
        root: Path,
        include_hidden: bool,
        max_scan_files: int,
        exclude_common: bool,
        progress: service._WalkProgress,
    ) -> Iterator[Path]:
        del include_hidden, max_scan_files, exclude_common
        for index in range(100):
            progress.scanned_files += 1
            yielded.append(index)
            yield root / f"hit_{index:03d}.txt"

    monkeypatch.setattr(service, "_iter_files", fake_iter)
    result = service.search_by_name_streaming(
        tmp_path,
        "hit_",
        regex=False,
        case_sensitive=False,
        glob=None,
        include_hidden=False,
        max_scan_files=100_000,
        exclude_common=True,
        offset=0,
        limit=5,
    )

    assert [item.name for item in result.items] == [f"hit_{index:03d}.txt" for index in range(5)]
    assert yielded == list(range(6))
    assert result.scanned_files == 6
    assert result.has_more is True
    assert result.scan_truncated is False


def test_streaming_name_search_offset_only_scans_until_next_page_is_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    yielded: list[int] = []

    def fake_iter(
        root: Path,
        include_hidden: bool,
        max_scan_files: int,
        exclude_common: bool,
        progress: service._WalkProgress,
    ) -> Iterator[Path]:
        del include_hidden, max_scan_files, exclude_common
        for index in range(100):
            progress.scanned_files += 1
            yielded.append(index)
            yield root / f"match_{index:03d}.txt"

    monkeypatch.setattr(service, "_iter_files", fake_iter)
    result = service.search_by_name_streaming(
        tmp_path,
        "match_",
        regex=False,
        case_sensitive=False,
        glob=None,
        include_hidden=False,
        max_scan_files=100_000,
        exclude_common=True,
        offset=3,
        limit=2,
    )

    assert [item.name for item in result.items] == ["match_003.txt", "match_004.txt"]
    assert yielded == list(range(6))
    assert result.has_more is True


def test_streaming_name_search_marks_scan_cap_as_unknown_more(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"hit_{index}.txt").write_text("", encoding="utf-8")

    result = service.search_by_name_streaming(
        tmp_path,
        "hit_",
        regex=False,
        case_sensitive=False,
        glob=None,
        include_hidden=False,
        max_scan_files=3,
        exclude_common=True,
        offset=0,
        limit=10,
    )

    assert len(result.items) == 3
    assert result.scanned_files == 3
    assert result.scan_truncated is True
    assert result.has_more is True
    assert result.continuation_available is False


def test_exact_name_search_keeps_sorted_exact_count_semantics(tmp_path: Path) -> None:
    for name in ("zeta.txt", "Alpha.txt", "middle.txt"):
        (tmp_path / name).write_text("", encoding="utf-8")
    server = ToolCapture()
    registry.register(cast(Any, server))

    result = server.functions["search_files"](
        str(tmp_path),
        ".txt",
        search_type="name",
        max_results=2,
    )

    assert result["count_mode"] == "exact"
    assert result["result_order"] == "path"
    assert result["total_count"] == 3
    assert result["count"] == 2
    assert result["has_more"] is True
    assert result["next_offset"] == 2
    assert [Path(item["path"]).name for item in result["items"]] == ["Alpha.txt", "middle.txt"]


def test_registry_streaming_mode_returns_unknown_total_and_traversal_order(tmp_path: Path) -> None:
    for index in range(10):
        (tmp_path / f"hit_{index:02d}.txt").write_text("", encoding="utf-8")
    server = ToolCapture()
    registry.register(cast(Any, server))

    result = server.functions["search_files"](
        str(tmp_path),
        "hit_",
        search_type="name",
        count_mode="none",
        max_results=3,
    )

    assert result["ok"] is True
    assert result["count_mode"] == "none"
    assert result["result_order"] == "traversal"
    assert result["total_count"] is None
    assert result["count"] == 3
    assert result["has_more"] is True
    assert result["next_offset"] == 3
    assert result["scanned_files"] <= 4
    assert all(item["matched_in"] == ["name"] for item in result["items"])


@pytest.mark.parametrize("search_type", ["content", "both"])
def test_streaming_count_mode_rejects_non_name_search(tmp_path: Path, search_type: str) -> None:
    server = ToolCapture()
    registry.register(cast(Any, server))

    result = server.functions["search_files"](
        str(tmp_path),
        "needle",
        search_type=search_type,
        count_mode="none",
    )

    assert result["ok"] is False
    assert result["error"] == "streaming_name_search_only"


def test_streaming_and_exact_name_matching_share_regex_glob_case_semantics(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "Alpha_TEST.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "beta_test.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "other.txt").write_text("", encoding="utf-8")

    exact, truncated = service.search_by_name(
        tmp_path,
        r"test\.py$",
        regex=True,
        case_sensitive=False,
        glob="*.py",
        include_hidden=False,
        max_scan_files=100,
        exclude_common=True,
    )
    streamed = service.search_by_name_streaming(
        tmp_path,
        r"test\.py$",
        regex=True,
        case_sensitive=False,
        glob="*.py",
        include_hidden=False,
        max_scan_files=100,
        exclude_common=True,
        offset=0,
        limit=10,
    )

    assert truncated is False
    assert set(exact) == set(streamed.items)
    assert {item.name for item in streamed.items} == {"Alpha_TEST.py", "beta_test.py"}
    assert streamed.has_more is False


def test_streaming_scan_cap_does_not_offer_non_progressing_offset(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"hit_{index}.txt").write_text("", encoding="utf-8")
    server = ToolCapture()
    registry.register(cast(Any, server))

    result = server.functions["search_files"](
        str(tmp_path),
        "hit_",
        search_type="name",
        count_mode="none",
        max_results=10,
        max_scan_files=3,
    )

    assert result["scan_truncated"] is True
    assert result["has_more"] is True
    assert result["next_offset"] is None


def test_search_files_schema_exposes_compatible_count_mode_default() -> None:
    tools = {tool.name: tool for tool in asyncio.run(create_server().list_tools())}
    schema = tools["search_files"].input_schema["properties"]["count_mode"]

    assert schema["default"] == "exact"
    assert set(schema["enum"]) == {"exact", "none"}


@pytest.mark.parametrize("partial", [False, True])
def test_ripgrep_content_search_uses_complete_nul_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, partial: bool,
) -> None:
    # These are wire records; Windows cannot create every POSIX filename.
    names = ["first\nsecond.txt", "unicode\u2028separator.txt", "سلام.txt"]
    paths = [str(tmp_path / name) for name in names]

    def run(command: list[str], **kwargs: Any) -> dict[str, Any]:
        assert "--null" in command
        assert kwargs["output_mode"] == "head" and kwargs["encoding"] == "latin-1"
        assert kwargs["stdout_limit"] == service._RG_PATH_CAPTURE_BYTES
        assert kwargs["stderr_limit"] == service._RG_ERROR_CAPTURE_BYTES
        wire = ("\0".join(paths) + "\0" + ("incomplete" if partial else "")).encode("utf-8").decode("latin-1")
        return {
            "exit_code": 0, "capture_complete": not partial, "timed_out": False,
            "stdout": {"text": wire, "truncated": partial},
            "stderr": {"text": ""},
        }

    monkeypatch.setattr(service.shutil, "which", lambda _: "rg")
    monkeypatch.setattr(service, "run_bounded", run)
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [Path(path) for path in paths]
    assert truncated is partial


@pytest.mark.skipif(os.name == "nt" or shutil.which("rg") is None, reason="requires POSIX filenames and ripgrep")
def test_real_ripgrep_preserves_newline_and_unicode_paths(tmp_path: Path) -> None:
    paths = {tmp_path / name for name in ["first\nsecond.txt", "unicode\u2028separator.txt", "سلام.txt", "plain.txt"]}
    for path in paths:
        path.write_text("needle", encoding="utf-8")
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert not truncated
    assert set(found) == paths


def test_ripgrep_path_records_bound_count_and_reject_invalid_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "_RG_MAX_PATHS", 3)
    wire = b"invalid-\xff.txt\0valid-\xef\xbf\xbd.txt\0plain.txt\0overflow.txt\0"
    found, truncated = service._rg_path_records(wire.decode("latin-1"))
    assert found == [Path("valid-\ufffd.txt"), Path("plain.txt")]
    assert truncated
    found, truncated = service._rg_path_records("a\0b\0c\0")
    assert found == [Path("a"), Path("b"), Path("c")] and not truncated
    found, truncated = service._rg_path_records("a\0b\0partial")
    assert found == [Path("a"), Path("b")] and truncated


@pytest.mark.skipif(os.name == "nt" or shutil.which("rg") is None, reason="requires POSIX filenames and ripgrep")
def test_real_ripgrep_never_aliases_invalid_utf8_path(tmp_path: Path) -> None:
    invalid = os.fsencode(tmp_path) + b"/same-\xff.txt"
    with open(invalid, "wb") as handle:
        handle.write(b"needle")
    replacement_name = tmp_path / "same-\ufffd.txt"
    replacement_name.write_text("does not match", encoding="utf-8")
    valid = tmp_path / "سلام.txt"
    valid.write_text("needle", encoding="utf-8")
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [valid]
    assert truncated


@pytest.mark.skipif(shutil.which("rg") is None, reason="requires ripgrep")
def test_real_ripgrep_bounded_capture_never_publishes_partial_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = {tmp_path / f"hit-{index}.txt" for index in range(4)}
    for path in paths:
        path.write_text("needle", encoding="utf-8")
    limit = max(len(str(path).encode("utf-8")) for path in paths) + 2
    monkeypatch.setattr(service, "_RG_PATH_CAPTURE_BYTES", limit)
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert truncated and len(found) == 1 and set(found) <= paths


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32"])
def test_fallback_search_preserves_encoding_and_universal_newlines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str,
) -> None:
    target = tmp_path / "match.txt"
    target.write_bytes("سلام\r\nStraße\rnext".encode(encoding))
    (tmp_path / "binary.txt").write_bytes(b"\x00needle")
    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    found, truncated = service.search_by_content(
        tmp_path, "STRASSE", regex=False, case_sensitive=False, glob="*.txt",
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [target] and not truncated
    found, truncated = service.search_by_content(
        tmp_path, r"سلام\nStraße\nnext", regex=True, case_sensitive=False, glob="*.txt",
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [target] and not truncated


def test_fallback_search_consumes_paths_incrementally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("needle", encoding="utf-8")
    second.write_text("other", encoding="utf-8")
    reads: list[Path] = []
    original = service._sample_encoding

    def observed(data: bytes, path: Path | None = None) -> str:
        assert path is not None
        reads.append(path)
        return original(data, path)

    def walk(*args: Any) -> Iterator[Path]:
        progress = args[-1]
        yield first
        assert reads == [first]
        yield second
        progress.truncated = True

    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    monkeypatch.setattr(service, "_sample_encoding", observed)
    monkeypatch.setattr(service, "_iter_files", walk)
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [first] and truncated
    assert reads == [first, second]


def test_fallback_search_bounds_read_chunks_when_file_grows_after_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "growing.txt"
    target.write_text("needle", encoding="utf-8")
    original = Path.open
    requested: list[int] = []
    consumed: list[int] = []

    class TrackedBytes(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            assert size is not None
            requested.append(size)
            chunk = super().read(size)
            consumed.append(len(chunk))
            return chunk

    def observed_open(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == target:
            return TrackedBytes(b"needle" + b"x" * 5_000_000)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    monkeypatch.setattr(Path, "open", observed_open)
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [] and not truncated
    assert requested and all(0 < size <= 65_536 for size in requested)
    assert sum(consumed) == 5_000_001


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32"])
@pytest.mark.parametrize("case_sensitive", [False, True])
def test_streamed_literal_matches_across_encoding_and_newline_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str, case_sensitive: bool,
) -> None:
    target = tmp_path / "boundary.txt"
    target.write_bytes(("x" * 65_533 + "🌱\r\nStraße\r\u0633\u0644\u0627\u0645").encode(encoding))
    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    for query in ("🌱\nStraße\n\u0633\u0644\u0627\u0645", "STRASSE", "not present"):
        normalized = target.read_text(encoding=encoding)
        expected = query in normalized if case_sensitive else query.casefold() in normalized.casefold()
        found, truncated = service.search_by_content(
            tmp_path, query, regex=False, case_sensitive=case_sensitive, glob=None,
            include_hidden=False, timeout_sec=10, exclude_common=True,
        )
        assert found == ([target] if expected else []) and not truncated


def test_fallback_search_deadline_does_not_publish_unfinished_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "unfinished.txt"
    target.write_text("needle", encoding="utf-8")
    original = Path.open
    clock = [0.0]

    class SlowBytes(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            assert size is not None
            chunk = super().read(size)
            clock[0] = 11.0
            return chunk

    def observed_open(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == target:
            return SlowBytes(b"needle" + b"x" * 100_000)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(Path, "open", observed_open)
    found, truncated = service.search_by_content(
        tmp_path, "needle", regex=False, case_sensitive=True, glob=None,
        include_hidden=False, timeout_sec=10, exclude_common=True,
    )
    assert found == [] and truncated
