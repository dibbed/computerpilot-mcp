from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from core import jobs
from core.jobs import JobStore


def seed(store: JobStore, count: int, status: str = "succeeded") -> None:
    now = time.time()
    with closing(store.connect()) as db, db:
        db.executemany(
            "INSERT INTO jobs (id,request_key,fingerprint,spec,status,created,updated) VALUES (?,?,?,?,?,?,?)",
            [(f"{i:032x}", str(i), "fingerprint", json.dumps({"encoding": "utf-8"}), status, now - 100, now)
             for i in range(count)],
        )


@pytest.mark.parametrize(
    "status,selects,expected_status",
    [("succeeded", 2, "succeeded"), ("running", 3, "interrupted"), ("queued", 2, "queued")],
)
def test_listing_fifty_rows_has_constant_select_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, selects: int, expected_status: str,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 50, status)
    statements: list[str] = []
    connect = store.connect

    def traced() -> Any:
        db = connect()
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(store, "connect", traced)
    result = store.list(0, 50)
    assert result["total_count"] == len(result["items"]) == 50
    assert sum(statement.startswith("SELECT") for statement in statements) == selects
    assert not any("SELECT * FROM jobs" in statement for statement in statements)
    assert not any("spec" in statement.casefold() for statement in statements if statement.startswith("SELECT"))
    assert all(row["status"] == expected_status for row in result["items"])
    assert all("spec" not in row and "fingerprint" not in row for row in result["items"])


def test_reconciliation_preserves_concurrent_worker_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, "running")

    def completed(pid: int | None, created: float | None) -> bool:
        store.update("0" * 32, status="succeeded", exit_code=0)
        return False

    monkeypatch.setattr(jobs, "_process_identity_alive", completed)
    result = store.list(0, 1)["items"][0]
    assert result["status"] == "succeeded"
    assert result["exit_code"] == 0


def test_store_instance_is_safe_for_independent_thread_connections(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 60)
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda _: store.list(10, 20), range(48)))
    assert all(result == results[0] for result in results)
    assert len(results[0]["items"]) == 20
    assert results[0]["truncated"] is True
    assert store.list(60, 20)["items"] == []


def test_status_lookup_does_not_load_private_command_spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1)
    statements: list[str] = []
    connect = store.connect

    def traced() -> Any:
        db = connect()
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(store, "connect", traced)
    assert store.get("0" * 32)["status"] == "succeeded"
    selects = [statement for statement in statements if statement.startswith("SELECT")]
    assert len(selects) == 1
    assert "SELECT * FROM jobs" not in selects[0]
    assert "spec" not in selects[0].casefold()
    assert "fingerprint" not in selects[0].casefold()


def test_orphan_cancel_wins_race_with_interrupted_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, "orphaned")
    job_id = "0" * 32
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET pid=12345,pid_created=1 WHERE id=?",
            (job_id,),
        )

    alive = True

    def same_process(pid: int | None, created: float | None) -> bool:
        return alive and pid == 12345 and created == 1

    def terminate(pid: int, *, force: bool = True, expected_created: float) -> dict[str, object]:
        nonlocal alive
        assert pid == 12345
        assert force is True
        assert expected_created == 1
        alive = False
        assert store.get(job_id)["status"] == "interrupted"
        return {"targeted_pids": [pid], "terminated_pids": [pid], "alive_pids": []}

    monkeypatch.setattr(jobs, "_process_identity_alive", same_process)
    monkeypatch.setattr("core.executor.terminate_process_tree", terminate)

    result = store.cancel(job_id)

    assert result["status"] == "cancelled"
    assert result["cancel_requested"] == 1
    assert store.raw(job_id)["status"] == "cancelled"


def test_output_reads_metadata_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1)
    directory = store.output_dir / ("0" * 32)
    directory.mkdir()
    (directory / "stdout.bin").write_bytes(b"complete")
    (directory / "stderr.bin").write_bytes(b"")
    reads = []
    raw = store.raw

    def counted(job_id: str) -> dict[str, Any]:
        reads.append(job_id)
        return raw(job_id)

    monkeypatch.setattr(store, "raw", counted)
    assert store.output("0" * 32)["stdout"]["text"] == "complete"
    assert reads == ["0" * 32]


@pytest.mark.parametrize(
    "status,child_alive,expected",
    [("running", False, "interrupted"), ("running", True, "orphaned"),
     ("orphaned", False, "interrupted"), ("queued", False, "timed_out")],
)
def test_output_preserves_encoding_during_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, child_alive: bool, expected: str,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, status)
    job_id = "0" * 32
    with closing(store.connect()) as db, db:
        db.execute("UPDATE jobs SET spec=?,pid=123,pid_created=1,queue_deadline=0 WHERE id=?",
                   (json.dumps({"encoding": "utf-16-le"}), job_id))
    directory = store.output_dir / job_id
    directory.mkdir()
    (directory / "stdout.bin").write_bytes("سلام".encode("utf-16-le"))
    (directory / "stderr.bin").write_bytes("خطا".encode("utf-16-le"))
    monkeypatch.setattr(jobs, "_process_identity_alive", lambda pid, created: child_alive and pid == 123)

    result = store.output(job_id)

    assert result["status"] == expected
    assert result["stdout"]["text"] == "سلام"
    assert result["stderr"]["text"] == "خطا"
    assert result["version"] == store.raw(job_id)["version"] == 2


def test_output_reconciliation_keeps_concurrent_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, "running")
    job_id = "0" * 32
    directory = store.output_dir / job_id
    directory.mkdir()
    (directory / "stdout.bin").write_bytes(b"done")
    (directory / "stderr.bin").touch()

    def completed(pid: int | None, created: float | None) -> bool:
        store.update(job_id, status="succeeded", exit_code=0)
        return False

    monkeypatch.setattr(jobs, "_process_identity_alive", completed)
    result = store.output(job_id)
    assert result["status"] == "succeeded"
    assert result["exit_code"] == 0
    assert result["version"] == store.raw(job_id)["version"]
    assert result["stdout"]["text"] == "done"


@pytest.mark.parametrize("status", ["running", "orphaned"])
def test_unverifiable_process_identity_does_not_release_job_capacity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, status)
    job_id = "0" * 32
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET worker_pid=12345,worker_created=1,pid=23456,pid_created=1 WHERE id=?",
            (job_id,),
        )

    def denied(pid: int) -> object:
        raise jobs.psutil.AccessDenied(pid=pid)

    monkeypatch.setattr(jobs.psutil, "Process", denied)
    assert store.get(job_id)["status"] == status
    if status == "orphaned":
        from core.errors import ToolError

        with pytest.raises(ToolError) as raised:
            store.cancel(job_id)
        assert raised.value.code == "process_identity_unavailable"
        assert store.raw(job_id)["status"] == "orphaned"


def test_orphan_cancel_requires_complete_termination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core.errors import ToolError

    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, "orphaned")
    job_id = "0" * 32
    with closing(store.connect()) as db, db:
        db.execute("UPDATE jobs SET pid=12345,pid_created=1 WHERE id=?", (job_id,))
    monkeypatch.setattr(jobs, "_process_identity_alive", lambda pid, created: True)
    monkeypatch.setattr("core.executor.terminate_process_tree", lambda *args, **kwargs: {"alive_pids": [12345]})
    with pytest.raises(ToolError) as raised:
        store.cancel(job_id)
    assert raised.value.code == "process_cleanup_incomplete"
    row = store.raw(job_id)
    assert row["status"] == "orphaned"
    assert row["cancel_requested"] == 1


def test_reconciliation_does_not_overwrite_newer_dispatch_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    seed(store, 1, "running")
    job_id = "0" * 32
    with closing(store.connect()) as db, db:
        db.execute("UPDATE jobs SET worker_pid=12345,worker_created=1 WHERE id=?", (job_id,))

    def observe(pid: int | None, created: float | None) -> bool:
        if pid == 12345:
            store.update(job_id, pid=23456, pid_created=2)
        return pid == 23456

    monkeypatch.setattr(jobs, "_process_identity_alive", observe)
    first = store.get(job_id)
    assert first["status"] == "running"
    assert first["pid"] == 23456


def test_same_process_fails_closed_when_process_metadata_is_inaccessible(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(pid: int) -> object:
        raise jobs.psutil.AccessDenied(pid=pid)

    monkeypatch.setattr(jobs.psutil, "Process", denied)

    assert jobs.same_process(12345, 1.0) is False
