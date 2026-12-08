from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def test_unified_soak_uses_shared_database_and_real_workers(tmp_path: Path) -> None:
    state = tmp_path / "authority"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(MCP_AUTHORITY_MODE="unified-preview", MCP_RUNTIME_STATE_DIR=str(state),
               MCP_RUNTIME_MEMORY_DIR=str(state / "memory"))
    code = """
import json,sys
from pathlib import Path
from scripts.prepare_unified_authority import prepare_empty
from scripts.workflow_soak import _run_soak_cycle
root=Path(sys.argv[1])
prepare_empty(root)
result=_run_soak_cycle(root,workflows=10,failures=1,uncertain=1,restarts=1,durable_jobs=2,
                       cycle=0,close_failed_fixtures=True,authority_mode='unified-preview')
print(json.dumps(result))
"""
    run = subprocess.run(
        [sys.executable, "-c", code, str(state)], cwd=Path(__file__).resolve().parents[1],
        env=env, capture_output=True, text=True, timeout=90, check=False,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["authority_mode"] == "unified-preview"
    assert result["durable_jobs"] == {"submitted": 2, "succeeded": 2, "active": 0}
    assert result["mcp_restart_checks"][0]["workflow_total"] == 10
    assert not (state / "jobs.sqlite3").exists()
    assert not (state / "workflows.sqlite3").exists()
    with closing(sqlite3.connect(state / "authority.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0] == 10
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None
