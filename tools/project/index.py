"""Bounded, version-aware metadata cache for Python project analysis."""

from __future__ import annotations

import ast
import hashlib
import io
import os
import sys
import threading
import tokenize
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any, Literal

from core.config import SETTINGS
from core.errors import ToolError
from core.resource_locks import canonical_path
from core.singleflight import SingleFlight

CACHE_ENTRY_OVERHEAD_BYTES = 256
MAX_PARSE_VERSION_RETRIES = 3
MAX_SOURCE_BYTES = 2 * 1024 * 1024
SOURCE_READ_CHUNK_BYTES = 64 * 1024
PROJECT_FILE_TOO_LARGE_MESSAGE = "Python source exceeds the 2 MiB analysis limit"
PROJECT_FILE_CHANGED_MESSAGE = "Python source changed while being read"


@dataclass(frozen=True, slots=True)
class FileVersion:
    mtime_ns: int
    size: int
    content_sha256: str


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    version: FileVersion
    data: bytes


@dataclass(frozen=True, slots=True)
class FunctionMetadata:
    qualified_name: str
    line: int
    end_line: int | None
    is_async: bool
    signature: str | None


@dataclass(frozen=True, slots=True)
class ClassMetadata:
    qualified_name: str
    line: int
    end_line: int | None
    bases: tuple[str, ...]
    method_count: int


@dataclass(frozen=True, slots=True)
class ImportMetadata:
    line: int
    source: str | None
    names: tuple[str, ...]
    level: int
    bindings: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class NameReference:
    name: str
    line: int
    column: int
    context: Literal["load", "store"]


@dataclass(frozen=True, slots=True)
class CallMetadata:
    name: str
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class PythonFileMetadata:
    path: str
    functions: tuple[FunctionMetadata, ...]
    classes: tuple[ClassMetadata, ...]
    imports: tuple[ImportMetadata, ...]
    references: tuple[NameReference, ...]
    calls: tuple[CallMetadata, ...]
    parse_error: str | None = None


@dataclass(slots=True)
class _CacheEntry:
    version: FileVersion
    metadata: PythonFileMetadata
    estimated_bytes: int


def _walk_qualified(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    found: list[tuple[str, ast.AST]] = []

    def visit(body: list[ast.stmt], prefix: str = "") -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qualified = f"{prefix}.{node.name}" if prefix else node.name
                found.append((qualified, node))
                visit(node.body, qualified)

    visit(tree.body)
    return found


def _dotted_name(node: ast.AST, *, max_parts: int = 32) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute) and len(parts) < max_parts:
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _stat_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # CPython 3.12+ Windows path stat preserves creation time in st_ctime,
    # while fstat exposes the real change time. Use the common birthtime
    # for cross-source identity; POSIX keeps the change-time check.
    stamp = getattr(info, "st_birthtime_ns", info.st_ctime_ns) if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, stamp


def _read_version(path: Path, *, retain_source: bool) -> tuple[FileVersion, bytes | None]:
    before = path.stat()
    if before.st_size > MAX_SOURCE_BYTES:
        raise ToolError("project_file_too_large", PROJECT_FILE_TOO_LARGE_MESSAGE)
    identity = _stat_identity(before)
    digest = hashlib.sha256()
    read = 0
    source: bytes | None = None
    with path.open("rb") as handle:
        # On modern Windows, compare handle change time to itself rather
        # than to path stat's creation time. Catch in-place edits too.
        opened = os.fstat(handle.fileno()) if os.name == "nt" and hasattr(before, "st_birthtime_ns") else None
        if opened is not None and _stat_identity(opened) != identity:
            raise ToolError("project_file_changed_during_parse", PROJECT_FILE_CHANGED_MESSAGE)
        if retain_source:
            source = handle.read(MAX_SOURCE_BYTES + 1)
            read = len(source)
            if read > MAX_SOURCE_BYTES:
                raise ToolError("project_file_too_large", PROJECT_FILE_TOO_LARGE_MESSAGE)
            digest.update(source)
        else:
            while True:
                chunk = handle.read(SOURCE_READ_CHUNK_BYTES)
                if not chunk:
                    break
                read += len(chunk)
                if read > MAX_SOURCE_BYTES:
                    raise ToolError("project_file_too_large", PROJECT_FILE_TOO_LARGE_MESSAGE)
                digest.update(chunk)
        finished = os.fstat(handle.fileno())
        if _stat_identity(finished) != identity or (opened is not None and opened.st_ctime_ns != finished.st_ctime_ns):
            raise ToolError("project_file_changed_during_parse", PROJECT_FILE_CHANGED_MESSAGE)
    if read != before.st_size or _stat_identity(path.stat()) != identity:
        raise ToolError("project_file_changed_during_parse", PROJECT_FILE_CHANGED_MESSAGE)
    version = FileVersion(mtime_ns=before.st_mtime_ns, size=before.st_size, content_sha256=digest.hexdigest())
    return version, source


def file_version(path: Path) -> FileVersion:
    """Return a bounded stat+content version without retaining source bytes."""
    return _read_version(path, retain_source=False)[0]


def read_source_snapshot(path: Path) -> SourceSnapshot:
    """Bind exactly the bytes to be parsed to their measured content version."""
    version, data = _read_version(path, retain_source=True)
    assert data is not None
    return SourceSnapshot(version, data)


class _SourceBuffer(io.BytesIO):
    def __init__(self, data: bytes, path: Path) -> None:
        super().__init__(data)
        # Match tokenize.open's encoding diagnostics, including the filename.
        self.name = str(path)


def build_python_metadata(path: Path, *, source_bytes: bytes | None = None) -> PythonFileMetadata:
    """Parse one Python file into compact metadata instead of retaining its AST."""

    try:
        if (path.stat().st_size if source_bytes is None else len(source_bytes)) > MAX_SOURCE_BYTES:
            return PythonFileMetadata(
                path=str(path),
                functions=(),
                classes=(),
                imports=(),
                references=(),
                calls=(),
                parse_error=f"Cannot parse {path}: {PROJECT_FILE_TOO_LARGE_MESSAGE}",
            )
        if source_bytes is None:
            with tokenize.open(path) as handle:
                source = handle.read(MAX_SOURCE_BYTES + 1)
        else:
            with _SourceBuffer(source_bytes, path) as buffer:
                encoding, _ = tokenize.detect_encoding(buffer.readline)
                buffer.seek(0)
                with io.TextIOWrapper(buffer, encoding=encoding, line_buffering=True) as handle:
                    source = handle.read(MAX_SOURCE_BYTES + 1)
        if len(source) > MAX_SOURCE_BYTES:
            return PythonFileMetadata(
                path=str(path),
                functions=(),
                classes=(),
                imports=(),
                references=(),
                calls=(),
                parse_error=f"Cannot parse {path}: {PROJECT_FILE_TOO_LARGE_MESSAGE}",
            )
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeError, OSError) as exc:
        return PythonFileMetadata(
            path=str(path),
            functions=(),
            classes=(),
            imports=(),
            references=(),
            calls=(),
            parse_error=f"Cannot parse {path}: {exc}",
        )

    functions: list[FunctionMetadata] = []
    classes: list[ClassMetadata] = []
    for qualified, node in _walk_qualified(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            try:
                signature = f"({ast.unparse(node.args)})"
            except Exception:
                signature = None
            functions.append(
                FunctionMetadata(
                    qualified_name=qualified,
                    line=node.lineno,
                    end_line=node.end_lineno,
                    is_async=isinstance(node, ast.AsyncFunctionDef),
                    signature=signature,
                )
            )
        elif isinstance(node, ast.ClassDef):
            classes.append(
                ClassMetadata(
                    qualified_name=qualified,
                    line=node.lineno,
                    end_line=node.end_lineno,
                    bases=tuple(ast.unparse(base) for base in node.bases[:10]),
                    method_count=sum(isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) for child in node.body),
                )
            )

    import_nodes: list[ast.Import | ast.ImportFrom] = []
    references: list[NameReference] = []
    calls: list[CallMetadata] = []
    seen_references: set[tuple[str, int, int, str]] = set()
    seen_calls: set[tuple[str, int, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            import_nodes.append(node)
        elif isinstance(node, ast.Name):
            context: Literal["load", "store"] = "store" if isinstance(node.ctx, (ast.Store, ast.Del)) else "load"
            reference_key = (node.id, node.lineno, node.col_offset, context)
            if reference_key not in seen_references:
                seen_references.add(reference_key)
                references.append(NameReference(name=node.id, line=node.lineno, column=node.col_offset, context=context))
        elif isinstance(node, ast.Call):
            name = _dotted_name(node.func)
            if name is not None:
                call_key = (name, node.lineno, node.col_offset)
                if call_key not in seen_calls:
                    seen_calls.add(call_key)
                    calls.append(CallMetadata(name=name, line=node.lineno, column=node.col_offset))

    imports: list[ImportMetadata] = []
    for node in sorted(import_nodes, key=lambda item: item.lineno):
        if isinstance(node, ast.Import):
            imports.append(
                ImportMetadata(
                    line=node.lineno,
                    source=None,
                    names=tuple(alias.name for alias in node.names),
                    level=0,
                    bindings=tuple((alias.asname or alias.name.split(".")[0], alias.name) for alias in node.names),
                )
            )
        else:
            source = node.module or ""
            imports.append(
                ImportMetadata(
                    line=node.lineno,
                    source=node.module,
                    names=tuple(alias.name for alias in node.names),
                    level=node.level,
                    bindings=tuple(
                        (
                            alias.asname or alias.name,
                            ".".join(part for part in (source, alias.name) if part),
                        )
                        for alias in node.names
                        if alias.name != "*"
                    ),
                )
            )

    return PythonFileMetadata(
        path=str(path),
        functions=tuple(functions),
        classes=tuple(classes),
        imports=tuple(imports),
        references=tuple(sorted(references, key=lambda item: (item.line, item.column, item.name, item.context))),
        calls=tuple(sorted(calls, key=lambda item: (item.line, item.column, item.name))),
    )


def _deep_size(value: Any, seen: set[int] | None = None) -> int:
    """Estimate retained Python-object bytes for enforcing a conservative cache budget."""

    if seen is None:
        seen = set()
    identity = id(value)
    if identity in seen:
        return 0
    seen.add(identity)
    total = sys.getsizeof(value)
    if is_dataclass(value) and not isinstance(value, type):
        for field in fields(value):
            total += _deep_size(getattr(value, field.name), seen)
    elif isinstance(value, (tuple, list, set, frozenset)):
        total += sum(_deep_size(item, seen) for item in value)
    elif isinstance(value, dict):
        total += sum(_deep_size(key, seen) + _deep_size(item, seen) for key, item in value.items())
    return total


class PythonMetadataCache:
    """Bounded LRU metadata cache with per-file-version single-flight parsing.

    Cache hits are validated by canonical path, mtime_ns, size, and SHA256. Concurrent
    callers requesting the same unchanged file version share one parse, while
    unrelated files stay concurrent. Explicit MCP mutations can invalidate one
    file or a whole directory subtree immediately; external edits still fall
    back to version validation on the next read.
    """

    def __init__(
        self,
        *,
        max_files: int | None = None,
        max_bytes: int | None = None,
        loader: Callable[[Path], PythonFileMetadata] | None = None,
    ) -> None:
        self.max_files = SETTINGS.ast_cache_max_files if max_files is None else max_files
        self.max_bytes = SETTINGS.ast_cache_max_bytes if max_bytes is None else max_bytes
        if self.max_files < 1 or self.max_bytes < 1:
            raise ValueError("Python metadata cache budgets must be positive.")
        self._loader = loader
        self._lock = threading.RLock()
        self._invalidation_epoch = 0
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._bytes = 0
        self._path_generations: dict[str, int] = {}
        self._active_loads: dict[str, int] = {}
        self._flights: SingleFlight[str, tuple[PythonFileMetadata, FileVersion]] = SingleFlight()

    @staticmethod
    def _version(path: Path) -> FileVersion:
        for _attempt in range(MAX_PARSE_VERSION_RETRIES - 1):
            try:
                return file_version(path)
            except ToolError as exc:
                if exc.code != "project_file_changed_during_parse":
                    raise
        return file_version(path)

    @staticmethod
    def _snapshot(path: Path) -> SourceSnapshot:
        for _attempt in range(MAX_PARSE_VERSION_RETRIES - 1):
            try:
                return read_source_snapshot(path)
            except ToolError as exc:
                if exc.code != "project_file_changed_during_parse":
                    raise
        return read_source_snapshot(path)

    def _cached_locked(self, key: str, version: FileVersion) -> PythonFileMetadata | None:
        cached = self._entries.get(key)
        if cached is None:
            return None
        if cached.version != version:
            self._entries.pop(key)
            self._bytes -= cached.estimated_bytes
            return None
        self._entries.move_to_end(key)
        return cached.metadata

    def get(self, path: Path) -> PythonFileMetadata:
        return self.get_versioned(path)[0]

    def get_versioned(self, path: Path) -> tuple[PythonFileMetadata, FileVersion]:
        target = path.resolve(strict=False)
        key = canonical_path(target)
        return self._flights.run(key, lambda: self._load_stable(target, key))

    def _load_stable(self, target: Path, key: str) -> tuple[PythonFileMetadata, FileVersion]:
        for _attempt in range(MAX_PARSE_VERSION_RETRIES):
            with self._lock:
                has_cached_entry = key in self._entries
            # Cold default loads hash and capture the source in one read. Warm
            # hits still stream the hash without allocating the whole file.
            snapshot = self._snapshot(target) if self._loader is None and not has_cached_entry else None
            version = snapshot.version if snapshot is not None else self._version(target)
            with self._lock:
                cached = self._cached_locked(key, version)
                if cached is not None:
                    return cached, version
                generation = self._path_generations.get(key, 0)
                self._active_loads[key] = self._active_loads.get(key, 0) + 1

            try:
                if self._loader is None:
                    if snapshot is None:
                        snapshot = self._snapshot(target)
                        if snapshot.version != version:
                            continue
                    metadata = build_python_metadata(target, source_bytes=snapshot.data)
                else:
                    metadata = self._loader(target)
                after = self._version(target)
                with self._lock:
                    invalidated = self._path_generations.get(key, 0) != generation
                if after != version or invalidated:
                    continue

                estimated = _deep_size(metadata) + _deep_size(version) + sys.getsizeof(key) + CACHE_ENTRY_OVERHEAD_BYTES
                with self._lock:
                    if self._path_generations.get(key, 0) != generation:
                        continue
                    if estimated <= self.max_bytes:
                        existing = self._entries.pop(key, None)
                        if existing is not None:
                            self._bytes -= existing.estimated_bytes
                        self._entries[key] = _CacheEntry(version=version, metadata=metadata, estimated_bytes=estimated)
                        self._bytes += estimated
                        self._evict_locked()
                return metadata, version
            finally:
                with self._lock:
                    remaining = self._active_loads.get(key, 1) - 1
                    if remaining > 0:
                        self._active_loads[key] = remaining
                    else:
                        self._active_loads.pop(key, None)
                        self._path_generations.pop(key, None)

        raise ToolError(
            "project_file_changed_during_parse",
            f"Python source changed repeatedly while being indexed: {target}",
        )

    def _evict_locked(self) -> None:
        while self._entries and (len(self._entries) > self.max_files or self._bytes > self.max_bytes):
            _, entry = self._entries.popitem(last=False)
            self._bytes -= entry.estimated_bytes

    def invalidate(self, path: str | Path, *, recursive: bool = False) -> int:
        key = canonical_path(path)
        prefix = key.rstrip("\\/") + os.sep
        removed = 0
        with self._lock:
            self._invalidation_epoch += 1
            candidates = set(self._entries) | set(self._active_loads)
            if recursive:
                affected = [candidate for candidate in candidates if candidate == key or candidate.startswith(prefix)]
            else:
                affected = [key] if key in candidates else []
            for affected_key in affected:
                self._path_generations[affected_key] = self._path_generations.get(affected_key, 0) + 1
                entry = self._entries.pop(affected_key, None)
                if entry is not None:
                    self._bytes -= entry.estimated_bytes
                    removed += 1
                if affected_key not in self._active_loads:
                    self._path_generations.pop(affected_key, None)
        return removed

    def clear(self) -> None:
        with self._lock:
            self._invalidation_epoch += 1
            for key in self._active_loads:
                self._path_generations[key] = self._path_generations.get(key, 0) + 1
            self._entries.clear()
            self._bytes = 0

    @property
    def invalidation_epoch(self) -> int:
        """Fence consumers even when a native write touched an uncached/non-Python path."""
        with self._lock:
            return self._invalidation_epoch

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "bytes": self._bytes,
                "max_files": self.max_files,
                "max_bytes": self.max_bytes,
            }


PYTHON_METADATA_CACHE = PythonMetadataCache()
