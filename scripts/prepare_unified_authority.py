"""Prepare an empty, disposable unified preview. Never migrate production state."""
from __future__ import annotations

import argparse
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from core.authority_schema import COMPONENTS, UNIFIED_SCHEMA_VERSION
from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from scripts.authority_rehearsal import rehearse


def prepare_empty(output: Path) -> Path:
    output = output.resolve()
    if output.exists():
        raise ValueError("Unified preview requires a new output directory.")
    with tempfile.TemporaryDirectory(prefix="unified-preview-", dir=output.parent) as temp:
        scratch = Path(temp)
        legacy = scratch / "legacy"
        legacy.mkdir()
        JobStore(legacy / "jobs.sqlite3")
        WorkflowStore(legacy / "workflows.sqlite3", recover=False).close()
        staged = scratch / "staged"
        rehearsal = rehearse(legacy, staged, offline_confirmed=True)
        if rehearsal["jobs"] or rehearsal["workflows"]:
            raise ValueError("Runtime preview accepts only empty source databases.")
        with closing(sqlite3.connect(staged / "authority.sqlite3")) as db, db:
            db.execute("CREATE TABLE authority_schema_versions (component TEXT PRIMARY KEY, version INTEGER NOT NULL)")
            db.executemany("INSERT INTO authority_schema_versions VALUES (?,?)", sorted(COMPONENTS.items()))
            db.execute(f"PRAGMA user_version={UNIFIED_SCHEMA_VERSION}")
        # Publish only after closing SQLite. Never clobber an existing destination.
        output.mkdir(exist_ok=False)
        (staged / "authority.sqlite3").rename(output / "authority.sqlite3")
    return output / "authority.sqlite3"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(prepare_empty(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
