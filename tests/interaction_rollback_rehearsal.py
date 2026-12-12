"""Disposable cross-version restore exercised explicitly by platform validation."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path

from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from scripts.prepare_unified_authority import migrate_offline

STABLE = "144788c0b6691177ff2ecba8a25e5f542d57210c"

# Both creation and recovery run under v0.11.0 imports in fresh interpreters.
_PREVIOUS = """
import sys
from pathlib import Path
sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
from core.config import SETTINGS
from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from test_authority_offline_migration import JOB_ID, source
from test_workflow_migrations import _seed_v024_database
assert SETTINGS.version == "0.11.0"
root = Path(sys.argv[2])
if sys.argv[1] == "create":
    seed = source(root.parent)
    root.mkdir()
    import shutil
    shutil.copyfile(seed / "jobs.sqlite3", root / "jobs.sqlite3")
    shutil.copytree(seed / "jobs", root / "jobs")
    _seed_v024_database(root / "workflows.sqlite3")
jobs = JobStore(root / "jobs.sqlite3")
assert jobs.output(JOB_ID)["stdout"]["text"] == "synthetic stdout"
store = WorkflowStore(root / "workflows.sqlite3", recover=False)
assert store.get("legacy-workflow")["state"] == "completed"
assert store.list_operations("legacy-workflow")["items"][0]["state"] == "succeeded"
store.close()
"""


def _inventory(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def test_stable_backup_migration_and_restore(tmp_path: Path) -> None:
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    previous = tmp_path / "stable"
    archive = tmp_path / "source.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), STABLE,
                    "core", "scripts", "tools", "tests"], check=True, timeout=60)
    with zipfile.ZipFile(archive) as snapshot:
        snapshot.extractall(previous)

    def stable(mode: str, root: Path) -> None:
        subprocess.run([sys.executable, "-I", "-B", "-c", _PREVIOUS, mode, str(root)], cwd=previous,
                       check=True, timeout=90)

    original = tmp_path / "original"
    stable("create", original)
    baseline = _inventory(original)
    backup = shutil.copytree(original, tmp_path / "backup")
    assert _inventory(backup) == baseline
    preview = tmp_path / "preview"
    report = migrate_offline(original, preview, offline_confirmed=True)
    assert report["jobs"] == report["workflows"] == 1 and report["runtime_activated"] is False
    authority = preview / "authority.sqlite3"
    assert JobStore(authority).output("a" * 32)["stdout"]["text"] == "synthetic stdout"
    with closing(WorkflowStore(authority, recover=False)) as store:
        assert store.get("legacy-workflow")["state"] == "completed"
        assert store.list_operations("legacy-workflow")["items"][0]["state"] == "succeeded"
    assert _inventory(original) == _inventory(backup) == baseline
    restored = shutil.copytree(backup, tmp_path / "restored")
    assert _inventory(restored) == baseline
    stable("restore", restored)
    proof = {"stable": STABLE, "candidate": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
             "backup": baseline, "migrated_sha256": report["candidate_database_sha256"],
             "reopened": True, "jobs": report["jobs"], "workflows": report["workflows"], "activated": False}
    target = Path(os.environ["RUNNER_TEMP"]) / "rollback.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, indent=2)
