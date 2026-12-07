"""Explicit, fail-closed schema contract for a disposable unified authority preview."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

UNIFIED_DB_NAME = "authority.sqlite3"
UNIFIED_SCHEMA_VERSION = 1001
COMPONENTS = {"jobs": 4, "workflows": 13}


def require_preview(db: sqlite3.Connection) -> None:
    version = int(db.execute("PRAGMA user_version").fetchone()[0])
    if version != UNIFIED_SCHEMA_VERSION:
        raise RuntimeError("Unified authority requires the prepared preview schema; offline rehearsals are not runnable.")
    try:
        components = {str(row[0]): int(row[1]) for row in db.execute("SELECT component,version FROM authority_schema_versions")}
    except sqlite3.Error:
        raise RuntimeError("Unified authority schema marker is missing.") from None
    if components != COMPONENTS:
        raise RuntimeError("Unified authority component schema mismatch.")


def is_preview_path(path: Path) -> bool:
    return path.name == UNIFIED_DB_NAME


def require_existing_preview(path: Path) -> None:
    if path.name in {"jobs.sqlite3", "workflows.sqlite3"} and os.path.lexists(path.parent / UNIFIED_DB_NAME):
        raise RuntimeError("Split authority cannot share a state directory with unified authority.")
    if is_preview_path(path):
        if any(os.path.lexists(path.parent / (name + suffix))
               for name in ("jobs.sqlite3", "workflows.sqlite3") for suffix in ("", "-wal", "-shm", "-journal")):
            raise RuntimeError("Unified authority cannot share a state directory with split authority.")
        from core.state_paths import unlinked_regular_file

        if not unlinked_regular_file(path):
            raise RuntimeError("Unified authority preview must be prepared explicitly before opening.")


def component_version(db: sqlite3.Connection, path: Path, component: str, expected: int) -> int:
    if is_preview_path(path):
        require_preview(db)
        if COMPONENTS[component] != expected:
            raise RuntimeError("Unified authority preview requires a coordinated schema upgrade.")
        return expected
    return int(db.execute("PRAGMA user_version").fetchone()[0])

def state_database(root: Path, mode: str, component: str) -> Path:
    if component not in COMPONENTS or mode not in {"split", "unified-preview"}:
        raise RuntimeError("Unsupported authority layout or component.")
    path = root / (UNIFIED_DB_NAME if mode == "unified-preview" else f"{component}.sqlite3")
    require_existing_preview(path)
    return path
