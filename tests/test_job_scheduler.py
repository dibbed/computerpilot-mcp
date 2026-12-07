from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import cast

import psutil
import pytest

from core import job_scheduler
from core import jobs as jobs_module
from core.jobs import JobStore
from core.resource_claims import path_claim


def _seed(store: JobStore, count: int) -> list[str]:
    now = time.time()
    ids = [f"{index + 500:032x}" for index in range(count)]
    def spec_for(job_id: str) -> str:
        return json.dumps({
            "command": ["fake"], "cwd": str(store.path.parent), "timeout_sec": 60.0, "encoding": "utf-8",
            "parallel_resources": [path_claim(store.path.parent / f"resource-{job_id}", "write").public()],
        }, sort_keys=True)
    with closing(store.connect()) as db, db:
        db.executemany(
            "INSERT INTO jobs (id,request_key,fingerprint,spec,status,created,updated,version) "
            "VALUES (?,?,?,?,?,?,?,1)",
            [(job_id, f"scheduler-{job_id}", f"fp-{job_id}", spec_for(job_id), "queued", now, now) for job_id in ids],
        )
    return ids


def test_adaptive_capacity_reduces_immediately_and_recovers_gradually() -> None:
    from core.job_policy import AdaptiveJobCapacity

    limiter = AdaptiveJobCapacity()
    gib = 1024 ** 3
    assert limiter.observe(8, cpu_percent=20, available_bytes=8*gib, total_bytes=16*gib) == 8
    assert limiter.observe(8, cpu_percent=95, available_bytes=8*gib, total_bytes=16*gib) == 4
    assert limiter.observe(8, cpu_percent=30, available_bytes=128*1024**2, total_bytes=16*gib) == 1
    for _ in range(2):
        assert limiter.observe(8, cpu_percent=20, available_bytes=8*gib, total_bytes=16*gib) == 1
    assert limiter.observe(8, cpu_percent=20, available_bytes=8*gib, total_bytes=16*gib) == 2
    assert limiter.observe(8, cpu_percent=85, available_bytes=8*gib, total_bytes=16*gib) == 2
    assert limiter.observe(1, cpu_percent=99, available_bytes=1, total_bytes=16*gib) == 1


def test_adaptive_scheduler_does_not_evict_existing_workers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    store = JobStore(tmp_path / "jobs.sqlite3")
    ids = _seed(store, 10)
    reservations, _ = store.reserve_worker_launches(max_running=4)
    assert len(reservations) == 4
    scheduler = job_scheduler.JobScheduler(store)
    monkeypatch.setattr(job_scheduler, "SETTINGS", replace(
        job_scheduler.SETTINGS, max_running_jobs=8, adaptive_job_capacity=True,
    ))
    from core.job_policy import HostPressureSample

    monkeypatch.setattr(job_scheduler, "_sample_host_pressure", lambda: HostPressureSample(time.monotonic(), 10, 128*1024**2, 16*1024**3))
    launched: list[str] = []
    monkeypatch.setattr(scheduler, "_launch_worker", lambda job_id, token: launched.append(job_id))
    scheduler.launch_once()
    assert launched == []
    assert all(store.raw(job_id)["status"] == "queued" for job_id in ids)
    assert all(store.raw(job_id)["launch_token"] == token for job_id, token in reservations)
    for job_id, _ in reservations:
        store.cancel(job_id)
    scheduler.launch_once()
    assert len(launched) == 1


def test_shared_adaptive_limit_is_not_reset_by_other_scheduler_instances(tmp_path: Path) -> None:
    from core.job_policy import HostPressureSample

    store = JobStore(tmp_path / "jobs.sqlite3")
    _seed(store, 12)
    now = time.monotonic() - 10
    gib = 1024**3

    def sample(offset: float, cpu: float, available: int = 8*gib) -> HostPressureSample:
        return HostPressureSample(now + offset, cpu, available, 16*gib)

    first, _ = store.reserve_worker_launches(max_running=8, pressure=sample(0, 95))
    assert len(first) == 4
    other = JobStore(store.path, initialize=False)
    assert other.reserve_worker_launches(max_running=8, pressure=sample(.5, 10))[0] == []
    for job_id, _ in first:
        store.cancel(job_id)
    critical, _ = other.reserve_worker_launches(max_running=8, pressure=sample(1, 10, 128*1024**2))
    assert len(critical) == 1
    for _ in range(4):
        # Repeated observation of one healthy sample must not multiply recovery
        # across processes. Nor may a stale sample overwrite critical pressure.
        assert store.reserve_worker_launches(max_running=8, pressure=sample(2, 20))[0] == []
        assert other.reserve_worker_launches(max_running=8, pressure=sample(0, 20))[0] == []
    assert store.reserve_worker_launches(max_running=8, pressure=sample(3, 20))[0] == []
    recovered, _ = other.reserve_worker_launches(max_running=8, pressure=sample(4, 20))
    assert len(recovered) == 1
    from core.job_policy import adaptive_capacity_snapshot

    snapshot = adaptive_capacity_snapshot(store.path, 8, True)
    assert snapshot["effective_limit"] == 2 and snapshot["healthy_samples"] == 0


def test_concurrent_reservation_never_launches_above_capacity(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    _seed(store, 20)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store.reserve_worker_launches(max_running=4), range(8)))

    reservations = [reservation for batch, _ in results for reservation in batch]
    assert len(reservations) == 4
    assert len({job_id for job_id, _ in reservations}) == 4
    with closing(store.connect()) as db:
        reserved = int(
            db.execute(
                "SELECT count(*) FROM jobs WHERE status='queued' AND launch_token IS NOT NULL"
            ).fetchone()[0]
        )
        running = int(db.execute("SELECT count(*) FROM jobs WHERE status='running'").fetchone()[0])
    assert reserved == 4
    assert running == 0


def test_equal_timestamps_preserve_enqueue_order(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    ids = _seed(store, 2)
    with closing(store.connect()) as db, db:
        db.execute("UPDATE jobs SET id=? WHERE id=?", ("f"*32, ids[0]))
        db.execute("UPDATE jobs SET id=? WHERE id=?", ("0"*32, ids[1]))
    reservations, _ = store.reserve_worker_launches(max_running=2)
    assert [job_id for job_id, _ in reservations] == ["f"*32, "0"*32]


def test_scheduler_queries_use_status_and_ordered_queue_indexes(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    _seed(store, 20)
    queries = (
        "SELECT count(*) FROM jobs WHERE status IN ('running','orphaned')",
        "SELECT count(*) FROM jobs WHERE status='queued' AND launch_token IS NOT NULL",
        "SELECT id FROM jobs WHERE status='queued' AND launch_token IS NULL AND cancel_requested=0 "
        "AND (queue_deadline IS NULL OR queue_deadline>0) ORDER BY created,rowid LIMIT 4",
    )
    with closing(store.connect()) as db:
        plans = [[str(row[3]) for row in db.execute("EXPLAIN QUERY PLAN " + query)] for query in queries]
    assert all(any("USING" in detail and "INDEX" in detail for detail in plan) for plan in plans)
    assert all("USE TEMP B-TREE FOR ORDER BY" not in detail for detail in plans[2])


def test_cross_process_reservations_do_not_exceed_capacity(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    _seed(store, 20)
    repo = Path(__file__).resolve().parents[1]
    go = tmp_path / "go"
    helper = tmp_path / "reserve_child.py"
    helper.write_text(
        "\n".join(
            [
                "import json, sys, time",
                "from pathlib import Path",
                f"sys.path.insert(0, {str(repo)!r})",
                "from core.jobs import JobStore",
                "db_path = Path(sys.argv[1])",
                "go = Path(sys.argv[2])",
                "ready = Path(sys.argv[3])",
                "store = JobStore(db_path, initialize=False)",
                "ready.write_text('ready', encoding='utf-8')",
                "deadline = time.monotonic() + 10",
                "while not go.exists():",
                "    if time.monotonic() >= deadline: raise SystemExit(3)",
                "    time.sleep(0.01)",
                "reservations, queued = store.reserve_worker_launches(max_running=4)",
                "print(json.dumps({'reservations': reservations, 'queued': queued}, sort_keys=True))",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    processes: list[subprocess.Popen[str]] = []
    for index in range(4):
        ready = tmp_path / f"ready-{index}"
        processes.append(
            subprocess.Popen(
                [sys.executable, str(helper), str(store.path), str(go), str(ready)],
                cwd=repo,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )

    deadline = time.monotonic() + 10
    while len(list(tmp_path.glob("ready-*"))) < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(list(tmp_path.glob("ready-*"))) == 4
    go.write_text("go", encoding="utf-8")

    reservations: list[list[str]] = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=20)
        assert process.returncode == 0, stderr
        payload = json.loads(stdout)
        reservations.extend(payload["reservations"])

    assert len(reservations) == 4
    assert len({job_id for job_id, _token in reservations}) == 4
    with closing(store.connect()) as db:
        reserved = int(
            db.execute(
                "SELECT count(*) FROM jobs WHERE status='queued' AND launch_token IS NOT NULL"
            ).fetchone()[0]
        )
    assert reserved == 4


def test_live_launch_reservation_is_not_duplicated(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    pid = os.getpid()
    created = psutil.Process(pid).create_time()
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET launch_token='live',launch_started=?,worker_pid=?,worker_created=? WHERE id=?",
            (time.time() - 60, pid, created, job_id),
        )

    reservations, queued = store.reserve_worker_launches(max_running=1)
    assert reservations == []
    assert queued == 1
    row = store.raw(job_id)
    assert row["launch_token"] == "live"


def test_unverifiable_launch_reservation_is_not_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET launch_token='unknown',launch_started=?,worker_pid=12345,worker_created=1 WHERE id=?",
            (time.time() - 60, job_id),
        )
    monkeypatch.setattr(jobs_module, "_process_identity_alive", lambda pid, created: None)
    assert store.reserve_worker_launches(max_running=1)[0] == []
    assert store.raw(job_id)["launch_token"] == "unknown"


def test_stale_launch_recovery_preserves_concurrent_worker_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET launch_token='original',launch_started=?,worker_pid=999999,worker_created=1 WHERE id=?",
            (time.time() - 60, job_id),
        )

    def observe(pid: int | None, created: float | None) -> bool:
        if pid == 999999:
            store.record_worker_launch(job_id, "original", worker_pid=os.getpid(), worker_created=psutil.Process().create_time())
            return False
        return True

    monkeypatch.setattr(jobs_module, "_process_identity_alive", observe)
    assert store.reserve_worker_launches(max_running=1)[0] == []
    row = store.raw(job_id)
    assert row["launch_token"] == "original"
    assert row["worker_pid"] == os.getpid()


def test_stale_launch_reservation_is_recovered_and_replaced(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    with closing(store.connect()) as db, db:
        db.execute(
            "UPDATE jobs SET launch_token='stale',launch_started=?,worker_pid=99999999,worker_created=0 WHERE id=?",
            (time.time() - 60, job_id),
        )

    reservations, queued = store.reserve_worker_launches(max_running=1)
    assert queued == 1
    assert len(reservations) == 1
    assert reservations[0][0] == job_id
    assert reservations[0][1] != "stale"
    assert store.raw(job_id)["launch_token"] == reservations[0][1]


def test_successful_worker_launch_survives_process_metadata_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    reservations, _ = store.reserve_worker_launches(max_running=1)
    token = reservations[0][1]

    class LaunchedProcess:
        pid = 12345

        def poll(self) -> int | None:
            return None

    class DeniedProcess:
        def __init__(self, pid: int) -> None:
            assert pid == LaunchedProcess.pid

        def create_time(self) -> float:
            raise psutil.AccessDenied(pid=LaunchedProcess.pid)

    monkeypatch.setattr(job_scheduler.subprocess, "Popen", lambda *args, **kwargs: LaunchedProcess())
    monkeypatch.setattr(job_scheduler, "_start_worker_reaper", lambda process: None)
    monkeypatch.setattr(job_scheduler.psutil, "Process", DeniedProcess)

    job_scheduler.JobScheduler(store)._launch_worker(job_id, token)

    row = store.raw(job_id)
    assert row["status"] == "queued"
    assert row["launch_token"] == token
    assert row["worker_pid"] == LaunchedProcess.pid
    assert row["worker_created"] is None


def test_exited_worker_cannot_record_reused_pid_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    token = store.reserve_worker_launches(max_running=1)[0][0][1]

    class ExitedWorker:
        pid = 12345

        def poll(self) -> int:
            return 1

    class ReusedPid:
        def __init__(self, pid: int) -> None:
            assert pid == ExitedWorker.pid

        def create_time(self) -> float:
            return 999.0

    monkeypatch.setattr(job_scheduler.subprocess, "Popen", lambda *args, **kwargs: ExitedWorker())
    monkeypatch.setattr(job_scheduler, "_start_worker_reaper", lambda process: None)
    monkeypatch.setattr(job_scheduler.psutil, "Process", ReusedPid)

    job_scheduler.JobScheduler(store)._launch_worker(job_id, token)

    row = store.raw(job_id)
    assert row["status"] == "queued"
    assert row["worker_pid"] == ExitedWorker.pid
    assert row["worker_created"] is None


def test_submit_tolerates_scheduler_precreated_output_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = "f" * 32
    directory = store.output_dir / job_id
    directory.mkdir()
    stdout = directory / "stdout.bin"
    stderr = directory / "stderr.bin"
    stdout.write_bytes(b"existing-output")
    stderr.write_bytes(b"existing-error")
    monkeypatch.setattr(jobs_module.uuid, "uuid4", lambda: type("FixedUUID", (), {"hex": job_id})())
    monkeypatch.setattr(job_scheduler, "ensure_job_scheduler", lambda store: None)

    result = store.submit(["fake"], tmp_path, 10.0, "precreated-output")

    assert result["job_id"] == job_id
    assert result["status"] == "queued"
    assert stdout.read_bytes() == b"existing-output"
    assert stderr.read_bytes() == b"existing-error"


def test_concurrent_scheduler_ensure_reuses_single_coordinator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeStore:
        path = tmp_path / "jobs.sqlite3"

        @staticmethod
        def has_queued_jobs() -> bool:
            return True

    created: list[FakeScheduler] = []
    barrier = threading.Barrier(2)

    class FakeScheduler:
        def __init__(self, store: object) -> None:
            self.store = store
            self.key = str(FakeStore.path)
            self.started = False
            created.append(self)

        @property
        def alive(self) -> bool:
            return self.started

        def launch_once(self) -> int:
            barrier.wait(timeout=5)
            return 1

        def start(self) -> None:
            self.started = True

        def wake(self) -> None:
            pass

    job_scheduler._SCHEDULERS.clear()
    monkeypatch.setattr(job_scheduler, "JobScheduler", FakeScheduler)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda _: job_scheduler.ensure_job_scheduler(cast(JobStore, FakeStore())), range(2))
            )
        assert len(created) == 1
        assert results[0] is results[1] is created[0]
    finally:
        job_scheduler._SCHEDULERS.clear()


def test_scheduler_start_failure_does_not_poison_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeStore:
        path = tmp_path / "jobs.sqlite3"

        @staticmethod
        def has_queued_jobs() -> bool:
            return True

    class FailingScheduler:
        def __init__(self, store: object) -> None:
            self.store = store

        def launch_once(self) -> int:
            return 1

        def start(self) -> None:
            raise RuntimeError("cannot start thread")

        def wake(self) -> None:
            pass

    job_scheduler._SCHEDULERS.clear()
    monkeypatch.setattr(job_scheduler, "JobScheduler", FailingScheduler)
    with pytest.raises(RuntimeError, match="cannot start thread"):
        job_scheduler.ensure_job_scheduler(cast(JobStore, FakeStore()))
    assert job_scheduler._SCHEDULERS == {}


def test_detached_worker_reaper_waits_without_affecting_child_lifetime() -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.05)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    job_scheduler._start_worker_reaper(process)
    deadline = time.monotonic() + 2
    while process.returncode is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert process.returncode == 0


def test_reserved_worker_claim_requires_matching_launch_token(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job_id = _seed(store, 1)[0]
    reservations, _ = store.reserve_worker_launches(max_running=1)
    token = reservations[0][1]
    pid = os.getpid()
    created = psutil.Process(pid).create_time()

    assert store.claim_for_execution(
        job_id,
        worker_pid=pid,
        worker_created=created,
        max_running=1,
        launch_token="wrong",
    ) == "terminal"
    assert store.raw(job_id)["status"] == "queued"
    assert store.claim_for_execution(
        job_id,
        worker_pid=pid,
        worker_created=created,
        max_running=1,
        launch_token=token,
    ) == "claimed"
    row = store.raw(job_id)
    assert row["status"] == "running"
    assert row["launch_token"] is None
    assert row["launch_started"] is None
