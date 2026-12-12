from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

import scripts.perf_benchmark as perf_benchmark
from core.jobs import JobStore
from core.registry import create_server
from scripts.perf_benchmark import (
    PROFILE_LIMITS,
    BenchmarkSkip,
    MiB,
    _artifact_inventory_once,
    _artifact_retention_once,
    _audit_batched_once,
    _audit_legacy_sync_once,
    _backup_inventory_once,
    _backup_retention_once,
    _browser_batch_once,
    _browser_pool_details,
    _cleanup_stale_temp_roots,
    _job_history_inventory_once,
    _job_history_retention_once,
    _job_wait_change_once,
    _job_wait_timeout_once,
    _launcher_validation_once,
    _lsp_session_case,
    _one_shot_request,
    _output_once,
    _prepare_python_fixture,
    _prepare_workflow_history_fixture,
    _project_lookup_once,
    _recovery_pagination_once,
    _stats,
    _uia_traversal_once,
    _workflow_checkpoint_once,
    _workflow_db_density_once,
    _workflow_execute_read_once,
    _workflow_health_once,
    _workflow_lease_renew_once,
    _workflow_queue_once,
    _workflow_start_once,
    _workflow_status_once,
    _workflow_store_reopen_once,
    build_parser,
    measure,
    run_benchmarks,
)


def _symlink_or_skip(link: Path, target: Path, *, target_is_directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except (NotImplementedError, OSError):
        pytest.skip("Symlink creation is unavailable in this test environment")


def test_job_benchmark_uses_real_independent_claims(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    result = perf_benchmark._job_batch_once(store, 3, 1)
    assert result["execution_mode"] == "declared_independent"
    assert result["states"] == ["succeeded"] * 3
    assert 0 < result["jobs_per_second"]
    assert result["peak_active_jobs"] <= result["max_running_jobs"]
    assert result["end_to_end_samples"] == 3 and result["p95_end_to_end_ms"] > 0
    assert 0 <= result["queue_to_spawn_samples"] <= 3
    assert result["sampled_host_available_min_mb"] > 0
    assert len(list(tmp_path.glob("benchmark-1-3-*.txt"))) == 3
    assert all(path.read_text() == "ok" for path in tmp_path.glob("benchmark-1-3-*.txt"))


def test_job_latency_metrics_do_not_invent_missing_dispatch_samples() -> None:
    result = perf_benchmark._job_latency_metrics([
        {"created": 10, "updated": 11, "pid_created": 10.1},
        {"created": 20, "updated": 22, "pid_created": None},
        {"created": 30, "updated": 29, "pid_created": 29},
    ])
    assert result == {
        "p95_end_to_end_ms": 2000, "end_to_end_samples": 2,
        "p95_queue_to_spawn_ms": 100, "queue_to_spawn_samples": 1,
    }


def test_benchmark_profiles_cover_planned_scale_points() -> None:
    full = PROFILE_LIMITS["full"]
    assert full["output_sizes"] == [1_024, 1_048_576, 100 * 1_048_576]
    assert full["ast_files"] == [100, 1_000, 10_000]
    assert full["search_files"] == [10_000, 100_000]
    assert full["job_counts"] == [1, 10, 50]
    assert full["browser_counts"] == [1, 5, 20]
    assert full["audit_events"] == [20_000]
    assert full["backup_files"] == [2_000]
    assert full["artifact_files"] == [5_000]
    assert full["job_history_rows"] == [2_000]
    assert full["extension_counts"] == [1, 2, 4]
    assert full["lsp_requests"] == [1, 10, 100]
    assert full["lsp_workspaces"] == [1, 2]
    quick = PROFILE_LIMITS["quick"]
    assert quick["extension_counts"] == [1, 2]
    assert quick["lsp_requests"] == [1, 10]


def test_native_batch_benchmark_counts_requests_and_checks_equal_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(perf_benchmark, "PROJECT_ROOT", tmp_path)
    report = perf_benchmark._native_batch_worker(1, include_powershell=False)
    assert report["workers_cleaned"] is True
    assert report["warmups"] == 5
    assert report["wire_scope"] == "NDJSON roundtrip of actual SDK messages; in-memory transport, no tunnel"
    assert report["denied_dispatches"] == 0
    assert report["tokenizer"] == "NOT_MEASURED"
    for count in (1, 4, 8, 16):
        direct = report["cases"][f"{count}/direct"]
        assert direct["peak_workers"] is None
        for parallel in (1, 2, 4):
            batch = report["cases"][f"{count}/batch{parallel}"]
            assert batch["errors"] == 0 and batch["output_sha256"] == direct["output_sha256"]
            assert batch["samples"][0]["requests"] == batch["samples"][0]["responses"] == 1
            assert direct["samples"][0]["requests"] == count
            assert batch["samples"][0]["request_frame_bytes"] > 0
            assert batch["samples"][0]["response_frame_bytes"] > 0
            assert 0 < batch["peak_workers"] <= parallel
            if count >= 4:
                assert batch["synthetic_wait_saving_percent"]["100"] >= 50


def test_production_batch_benchmark_dispatches_real_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    from core import config
    from tools.filesystem.batch import BatchReader

    monkeypatch.setattr(perf_benchmark, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path / "state", memory_dir=tmp_path / "memory"))
    calls: list[int] = []
    original = BatchReader.execute

    async def observed(self: Any, root: str, items: Any, max_parallel: int = 1, timeout_sec: float = 10) -> Any:
        calls.append(len(items))
        return await original(self, root, items, max_parallel, timeout_sec)

    monkeypatch.setattr(BatchReader, "execute", observed)
    report = perf_benchmark._native_batch_worker(1, include_powershell=False, production=True)
    assert report["prototype_only"] is False
    assert report["transport"] == "memory" and report["measurement_kind"] == "LOCAL"
    assert report["paired_single_file_overhead"]["count"] == 1
    assert report["production_connection_closed"] is True
    assert set(calls) == {1, 4, 8, 16} and len(calls) == 4 * 3 * 6
    for count in (1, 4, 8, 16):
        direct = report["cases"][f"{count}/direct"]
        assert direct["peak_workers"] is None
        for parallel in (2, 4):
            concurrent = report["cases"][f"{count}/direct_parallel{parallel}"]
            assert concurrent["errors"] == 0 and concurrent["output_sha256"] == direct["output_sha256"]
            assert concurrent["samples"][0]["requests"] == concurrent["samples"][0]["responses"] == count
            assert 0 < concurrent["peak_client_calls"] <= parallel
            assert concurrent["synthetic_wait_saving_percent"]["100"] == (0 if count == 1 else {2: 50, 4: 75}[parallel])
            if count >= 4:
                assert concurrent["peak_client_calls"] > 1
        for parallel in (1, 2, 4):
            batch = report["cases"][f"{count}/batch{parallel}"]
            assert batch["errors"] == 0 and batch["output_sha256"] == direct["output_sha256"]
            assert batch["samples"][0]["requests"] == batch["samples"][0]["responses"] == 1
    assert report["workers_cleaned"] is True
    assert report["production_batch_counters_final"] == {
        "active_batches": 0, "active_reads": 0, "reserved_response_bytes": 0,
    }
    assert report["production_claims_final"] == {
        "active_resource_request_count": 0, "pending_resource_request_count": 0, "quarantined_resource_request_count": 0,
    }


def test_paired_batch_overhead_uses_matching_rounds_and_nearest_rank() -> None:
    direct = [{"round": i, "elapsed_ms": 10} for i in range(4)]
    batch = [{"round": i, "elapsed_ms": 10 + value} for i, value in enumerate((-1, 1, 3, 9))]
    result = perf_benchmark._paired_batch_overhead(direct, batch)
    assert result["p50_ms"] == 2 and result["p95_ms"] == 9
    assert result["passed"] is False and result["limit_ms"] == 5
    with pytest.raises(ValueError, match="round"):
        perf_benchmark._paired_batch_overhead(direct, list(reversed(batch)))


def test_thirty_round_prototype_is_not_production_acceptance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(perf_benchmark, "PROJECT_ROOT", tmp_path)
    report = perf_benchmark._native_batch_worker(30, include_powershell=False)
    assert report["prototype_only"] is True and report["acceptance_eligible"] is False


def test_owned_batch_transport_refuses_the_operator_checkout_before_activation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(perf_benchmark, "create_server", lambda: pytest.fail("Activated the operator server"))
    with pytest.raises(ValueError, match="isolated"):
        perf_benchmark._native_batch_server("unused", "http")


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_production_batch_owned_transports_drain_and_reap(
    transport: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tempfile

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", None)
    report = perf_benchmark._exec_cost_once(1, False, suite="native_batch_production", native_batch_transport=transport)
    assert report["status"] == "ok" and report["transport"] == transport
    assert report["server_process_exited"] and report["production_connection_closed"] and report["workers_cleaned"]
    assert report["catalog"]["scope"] == "full_opt_in" and report["catalog"]["tool_count"] > 100
    if transport == "http":
        assert report["http_unauthenticated_denied"] is True
    assert 1 <= report["server_peak_reads"] <= 4
    assert report["cases"]["4/direct"]["samples"][0]["requests"] == 4
    assert report["cases"]["4/batch4"]["samples"][0]["requests"] == 1


def test_native_direct_parallel_reads_overlap_on_the_actual_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp import Client
    from mcp.server import MCPServer

    from tools.filesystem import registry as filesystem_registry
    from tools.filesystem import service

    barrier = threading.Barrier(2)
    original = service.read_window

    def read(*args: Any, **kwargs: Any) -> dict[str, Any]:
        barrier.wait(timeout=5)
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "read_window", read)
    server = MCPServer("parallel-read-proof")
    filesystem_registry.register(server)
    path = tmp_path / "read.txt"
    path.write_text("parallel fixture", encoding="utf-8")

    async def scenario() -> None:
        async with Client(server) as client:
            results = await asyncio.gather(*(client.call_tool("read_file", {"path": str(path)}) for _ in range(2)))
            assert all(result.structured_content["content"] == "parallel fixture" for result in results)

    asyncio.run(scenario())


def test_production_benchmark_requires_explicit_report_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(perf_benchmark, "_cleanup_managed_reports", lambda: pytest.fail("Touched managed report state"))
    with pytest.raises(SystemExit):
        perf_benchmark.main(["--suite", "native_batch_production", "--runs", "1"])


def test_production_benchmark_rejects_mixed_suites_before_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(perf_benchmark, "_cleanup_stale_temp_roots", lambda: pytest.fail("Touched managed benchmark state"))
    with pytest.raises(ValueError, match="production"):
        perf_benchmark.run_benchmarks(
            profile="quick", runs=1, suites={"native_batch_production", "catalog"}, include_jobs=False, include_browser=False,
        )


def test_production_benchmark_does_not_write_parent_timing_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import timings

    for directory in ("core", "tools", "scripts"):
        (tmp_path / directory).mkdir()
    monkeypatch.setattr(perf_benchmark, "PROJECT_ROOT", tmp_path)
    timing_log = tmp_path / "operator-timings.jsonl"
    monkeypatch.setenv("MCP_TIMINGS", "1")
    monkeypatch.setenv("MCP_TIMINGS_FILE", str(timing_log))
    enqueued: list[Any] = []
    monkeypatch.setattr(timings, "_enqueue_record", lambda *args: enqueued.append(args))

    def simulated_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        timings.record_timing("benchmark-test", 1)
        variants = ["direct", "direct_parallel2", "direct_parallel4", "batch1", "batch2", "batch4"]
        if perf_benchmark.shutil.which("pwsh") or perf_benchmark.shutil.which("powershell"):
            variants.append("powershell")
        cases = {f"{count}/{variant}": {"status": "ok", "comparable": True, "count": 1, "errors": 0, "samples": [{}]}
                 for count in (1, 4, 8, 16) for variant in variants}
        details = {"workers_cleaned": True, "cases": cases, "transport": "memory", "warmups": 5, "repeats": 1}
        return {"exit_code": 0, "ok": True, "timed_out": False, "capture_complete": True,
                "stdout": {"text": json.dumps(details)}}

    monkeypatch.setattr(perf_benchmark, "run_bounded", simulated_run)
    result = perf_benchmark._exec_cost_once(1, False, suite="native_batch_production")
    assert result["status"] == "ok" and not enqueued and not timing_log.exists()


def test_benchmark_unreadable_launcher_does_not_weaken_strict_hashing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    launcher = tmp_path / "pwsh.EXE"
    launcher.write_bytes(b"executable")
    digest, status = perf_benchmark._benchmark_launcher_fingerprint(str(launcher))
    assert status == "verified" and len(digest or "") == 64

    def fail_to_open(_: Path) -> str:
        raise OSError(22, "unreadable Windows Store launcher")

    monkeypatch.setattr(perf_benchmark, "_hash_file", fail_to_open)
    assert perf_benchmark._benchmark_launcher_fingerprint(str(launcher)) == (None, "unreadable_launcher")
    assert perf_benchmark._benchmark_launcher_fingerprint(None) == (None, "unavailable")
    with pytest.raises(OSError):
        perf_benchmark._hash_file(launcher)


def test_exec_cost_suite_rejects_unequal_or_failed_samples() -> None:
    summarize = perf_benchmark._exec_cost_summary
    good = {"elapsed_ms": 2.0, "sha256": "a" * 64, "process_launches": 0, "claim_wait_ms": 0.0}
    result = summarize([good, {**good, "elapsed_ms": 4.0}], "a" * 64)
    assert result["status"] == "ok"
    assert result["p50_ms"] == 3.0
    assert result["p95_ms"] >= result["p50_ms"]
    assert result["p99_exploratory"] is True
    for samples in ([{**good, "sha256": "b" * 64}], [{"error": "canary-private-payload"}], []):
        failed = summarize(samples, "a" * 64)
        assert failed["status"] == "error"
        assert failed["comparable"] is False
        assert "p50_ms" not in failed
        assert "canary-private-payload" not in json.dumps(failed)


def test_exec_cost_registered_suite_uses_requested_repeats(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, bool]] = []

    def fake(repeats: int, include_jobs: bool) -> dict[str, Any]:
        calls.append((repeats, include_jobs))
        return {"name": "exec_cost", "status": "ok"}

    monkeypatch.setattr(perf_benchmark, "_exec_cost_once", fake)
    monkeypatch.setattr(perf_benchmark, "_cleanup_stale_temp_roots", lambda: 0)
    assert build_parser().parse_args(["--suite", "exec_cost"]).suites == ["exec_cost"]
    report = run_benchmarks(profile="quick", runs=30, suites={"exec_cost"}, include_jobs=True, include_browser=False)
    assert calls == [(30, True)]
    assert report["results"] == [{"name": "exec_cost", "status": "ok"}]


def test_exec_cost_real_sdk_paths_are_equivalent_and_isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(perf_benchmark.subprocess, "check_output", lambda *a, **k: pytest.fail("benchmark requires Git metadata"))
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path / "must-not-create"))
    monkeypatch.setenv("MCP_WORKFLOW_DAG_ENABLED", "1")
    monkeypatch.setenv("MCP_TOOL_PROFILE", "coding_core")
    from core.resource_claims import coordination_claim, managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore

    # The worker is an isolated synthetic fixture. Preserve bounded failure
    # diagnostics rather than reducing a child timeout or checksum error to
    # an uninformative status assertion.
    original_run = perf_benchmark.run_bounded
    diagnostic: dict[str, Any] = {}

    def observed_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = original_run(*args, **kwargs)
        diagnostic.update({key: result.get(key) for key in (
            "ok", "capture_complete", "timed_out", "exit_code", "duration_ms",
        )})
        diagnostic["stderr_tail"] = result.get("stderr", {}).get("text", "")[-2000:]
        return result

    monkeypatch.setattr(perf_benchmark, "run_bounded", observed_run)
    parent = WorkflowStore(tmp_path / "parent" / "workflows.sqlite3", recover=False)
    with managed_resource_claims(
        (coordination_claim(exclusive=True), path_claim(tmp_path, "write", scope="subtree")),
        category="test", store=parent,
    ):
        report = perf_benchmark._exec_cost_once(1, True)
        assert parent.health_summary()["active_resource_request_count"] == 1
    assert parent.health_summary()["active_resource_request_count"] == 0
    assert report["status"] == "ok", {"report": report, "child": diagnostic}
    assert report["workers_cleaned"] is True
    assert not (tmp_path / "must-not-create").exists()
    assert len(report["cases"]) == (12 if report["powershell_available"] else 10)
    for case in report["cases"].values():
        assert case["status"] == "ok"
        assert case["count"] == 1
        assert case["errors"] == 0
    assert report["cases"]["short/job"]["output_sha256"] == report["cases"]["short/direct"]["output_sha256"]


def test_exec_cost_timeout_scales_with_warmups_and_cases(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    observed: dict[str, Any] = {}

    def timed_out(*args: Any, **kwargs: Any) -> dict[str, Any]:
        observed.update(kwargs)
        return {"exit_code": 1, "timed_out": True, "stdout": {"text": ""}, "stderr": {"text": ""}}

    monkeypatch.setattr(perf_benchmark, "run_bounded", timed_out)
    report = perf_benchmark._exec_cost_once(1, True)
    retained = Path(report["retained_fixture"])
    import shutil

    try:
        assert report["status"] == "error"
        assert report["comparable"] is False
        assert report["error"] == "isolated_benchmark_timeout"
        assert report["timed_out"] is True
        assert report["exit_code"] == 1
        # 5 warmups + 1 repeat over 12 cases must not reuse the old 150 s ceiling.
        assert observed["timeout_sec"] == report["timeout_sec"] >= 300
    finally:
        assert retained.parent.resolve() == Path(perf_benchmark.tempfile.gettempdir()).resolve()
        shutil.rmtree(retained)


@pytest.mark.parametrize(("timed_out", "complete", "expected"), [
    (True, True, "isolated_benchmark_timeout"),
    (False, False, "isolated_benchmark_capture_incomplete"),
])
def test_exec_cost_never_accepts_zero_exit_without_timely_complete_capture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, timed_out: bool, complete: bool, expected: str,
) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    result = {"exit_code": 0, "ok": False, "timed_out": timed_out, "capture_complete": complete,
              "stdout": {"text": json.dumps({"workers_cleaned": True, "cases": {}})}, "stderr": {"text": ""}}
    monkeypatch.setattr(perf_benchmark, "run_bounded", lambda *a, **k: result)
    report = perf_benchmark._exec_cost_once(1, False)
    assert report["status"] == "error" and report["comparable"] is False
    assert report["error"] == expected
    assert Path(report["retained_fixture"]).is_dir()


@pytest.mark.parametrize("cases", [{}, {"read/native": {"status": "ok", "count": 1, "errors": 0}}])
def test_exec_cost_does_not_accept_incomplete_case_manifest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cases: dict[str, Any],
) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    details = {"workers_cleaned": True, "warmups": 5, "repeats": 1,
               "job_cases_enabled": False, "powershell_available": False, "cases": cases}
    result = {"exit_code": 0, "ok": True, "timed_out": False, "capture_complete": True,
              "stdout": {"text": json.dumps(details)}, "stderr": {"text": ""}}
    monkeypatch.setattr(perf_benchmark, "run_bounded", lambda *a, **k: result)
    with pytest.raises(RuntimeError, match="cleanup or correctness is unverified"):
        perf_benchmark._exec_cost_once(1, False)
    assert len(list(tmp_path.glob("computerpilot-exec-cost-*/source"))) == 1


@pytest.mark.parametrize("repeats", [0, 101])
def test_exec_cost_bounds_work_before_launch(repeats: int) -> None:
    with pytest.raises(ValueError, match="paired repeats"):
        perf_benchmark._exec_cost_once(repeats, False)


def test_exec_cost_retains_failed_fixture_without_raw_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["env"]["MCP_WORKFLOW_DAG_ENABLED"] == "0"
        return {"exit_code": 1, "stderr": {"text": "secret-canary"}}

    monkeypatch.setattr(perf_benchmark, "run_bounded", fail)
    report = perf_benchmark._exec_cost_once(1, False)
    retained = Path(report["retained_fixture"])
    try:
        assert report["status"] == "error"
        assert report["comparable"] is False
        assert retained.is_dir()
        assert "secret-canary" not in json.dumps(report)
    finally:
        # This fake never spawned a worker; its disposable fixture can be removed.
        import shutil

        assert retained.parent.resolve() == Path(perf_benchmark.tempfile.gettempdir()).resolve()
        shutil.rmtree(retained)


_LSP_DETAIL_KEYS = {
    "elapsed",
    "p50",
    "p95",
    "p99",
    "spawns",
    "restarts",
    "max_queue",
    "peak_rss",
    "open_handles",
    "errors",
}


def test_lsp_benchmark_reports_spawn_counts_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    persistent = _lsp_session_case(4, 2, True)
    warmed = _lsp_session_case(1, 2, True)
    cold = _lsp_session_case(1, 1, True)
    one_shot = _lsp_session_case(2, 1, False)

    assert persistent["spawns"] == 2
    assert warmed["spawns"] == 2
    assert cold["spawns"] == 1
    assert one_shot["spawns"] == 2
    for name, case in (
        ("persistent", persistent),
        ("warmed", warmed),
        ("cold", cold),
        ("one_shot", one_shot),
    ):
        assert set(case) == _LSP_DETAIL_KEYS, name
        assert case["errors"] == 0, name
        assert case["restarts"] == 0, name
        assert cast(float, case["elapsed"]) > 0, name
        assert 0 <= cast(float, case["p50"]) <= cast(float, case["p99"]), name
        assert 0 <= cast(float, case["p95"]) <= cast(float, case["p99"]), name
        assert cast(int, case["max_queue"]) >= 0, name
        assert cast(float, case["peak_rss"]) > 0, name
        assert cast(int, case["open_handles"]) > 0, name


def test_one_shot_request_samples_while_request_is_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    release = threading.Event()

    class FakeClient:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def request(self, *_args: object, **_kwargs: object) -> object:
            assert release.wait(2)
            return {}

    def sample() -> None:
        calls.append(1)
        if len(calls) >= 2:
            release.set()

    monkeypatch.setattr(perf_benchmark, "LspClient", FakeClient)
    monkeypatch.setattr(perf_benchmark, "command_for", lambda _provider: ["python"])
    sampler: Any = SimpleNamespace(_sample_once=sample)
    succeeded, elapsed_ms = _one_shot_request(cast(Any, object()), tmp_path, 0, sampler)

    assert succeeded is True
    assert elapsed_ms > 0
    assert len(calls) >= 2


def test_lsp_benchmark_fails_closed_on_request_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))

    class FailingClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def request(self, *args: object, **kwargs: object) -> object:
            raise RuntimeError("boom")

    monkeypatch.setattr(perf_benchmark, "LspClient", FailingClient)
    result = measure("lsp_failure", lambda: _lsp_session_case(1, 1, False), 1)
    assert result["status"] == "error"
    assert result["error"] == "RuntimeError"
    assert "LSP request" in result["message"]


def test_lsp_persistent_benchmark_fails_closed_on_request_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))

    async def failing_arequest(*args: object, **kwargs: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(perf_benchmark.LspSessionManager, "arequest", failing_arequest)
    result = measure("lsp_persistent_failure", lambda: _lsp_session_case(1, 1, True), 1)
    assert result["status"] == "error"
    assert result["error"] == "RuntimeError"
    assert "LSP request" in result["message"]


def test_lsp_persistent_benchmark_fails_closed_on_warmup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    calls = 0

    async def warmup_failing_arequest(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("warmup boom")
        return {"ok": True}

    monkeypatch.setattr(perf_benchmark.LspSessionManager, "arequest", warmup_failing_arequest)
    result = measure("lsp_warmup_failure", lambda: _lsp_session_case(1, 1, True), 1)
    assert result["status"] == "error"
    assert result["error"] == "RuntimeError"
    assert "LSP request" in result["message"]
    assert calls == 2


def test_lsp_suite_runs_through_benchmark_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    parser = build_parser()
    assert parser.parse_args(["--suite", "lsp"]).suites == ["lsp"]

    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"lsp"},
        include_jobs=False,
        include_browser=False,
    )
    cases = {item["name"]: item for item in report["results"]}
    expected_spawns = {
        f"lsp_persistent_{requests}_requests_{workspaces}_workspaces": workspaces
        for requests in (1, 10)
        for workspaces in (1, 2)
    }
    expected_spawns.update({
        f"lsp_one_shot_{requests}_requests_{workspaces}_workspaces": requests
        for requests in (1, 10)
        for workspaces in (1, 2)
    })
    assert set(cases) == set(expected_spawns)
    assert len(report["results"]) == len(expected_spawns)
    assert all(item["status"] == "ok" for item in report["results"])
    for name, expected in expected_spawns.items():
        details = cases[name]["details"]
        assert details["errors"] == 0, name
        assert details["spawns"] == expected, name


def test_browser_pool_details_report_instances_contexts_and_keys() -> None:
    manager = SimpleNamespace(
        _pools={
            "chromium": SimpleNamespace(
                active_contexts=5,
                key=SimpleNamespace(browser_name="chromium", headless=True),
            ),
            "firefox": SimpleNamespace(
                active_contexts=5,
                key=SimpleNamespace(browser_name="firefox", headless=True),
            ),
        }
    )
    details = _browser_pool_details(manager, 10)
    assert details["sessions"] == 10
    assert details["browser_instances"] == 2
    assert details["contexts"] == 10
    assert details["pool_keys"] == [
        {"browser": "chromium", "headless": True, "active_contexts": 5},
        {"browser": "firefox", "headless": True, "active_contexts": 5},
    ]


def test_browser_batch_reports_open_navigation_and_cleanup_timings(monkeypatch: pytest.MonkeyPatch) -> None:
    import tools.browser.manager as browser_manager_module

    class FakeManager:
        def __init__(self) -> None:
            self._pools = {
                "chromium": SimpleNamespace(
                    active_contexts=2,
                    key=SimpleNamespace(browser_name="chromium", headless=True),
                )
            }
            self._playwright = SimpleNamespace(stop=AsyncMock())

        async def open(self, *args: object, **kwargs: object) -> dict[str, bool]:
            await asyncio.sleep(0)
            return {"ok": True}

        async def close(self, session_id: str) -> dict[str, bool]:
            await asyncio.sleep(0)
            return {"ok": True}

    monkeypatch.setattr(browser_manager_module, "BrowserManager", FakeManager)
    details = _browser_batch_once(2)
    assert details["browser_instances"] == 1
    assert details["contexts"] == 2
    assert details["open_latency_ms"] >= 0
    assert details["parallel_navigation_ms"] >= 0
    assert details["cleanup_latency_ms"] >= 0


def test_stats_are_stable_and_population_based() -> None:
    result = _stats([1.0, 2.0, 3.0])
    assert result == {
        "min_ms": 1.0,
        "median_ms": 2.0,
        "mean_ms": 2.0,
        "max_ms": 3.0,
        "stdev_ms": 0.816,
    }


def test_measure_reports_success_skip_and_error() -> None:
    success = measure("success", lambda: {"value": 1}, 2)
    assert success["status"] == "ok"
    assert success["runs"] == 2
    assert success["details"] == {"value": 1}

    def skipped() -> dict[str, object]:
        raise BenchmarkSkip("optional dependency unavailable")

    skipped_result = measure("skipped", skipped, 1)
    assert skipped_result == {
        "name": "skipped",
        "status": "skipped",
        "reason": "optional dependency unavailable",
    }

    def failed() -> dict[str, object]:
        raise ValueError("boom")

    failed_result = measure("failed", failed, 1)
    assert failed_result["status"] == "error"
    assert failed_result["error"] == "ValueError"
    assert failed_result["message"] == "boom"



def test_measure_preserves_per_run_details() -> None:
    values = iter([1, 2, 3])
    report = measure("per-run", lambda: {"count": next(values)}, 3)
    assert report["sample_details"] == [{"count": 1}, {"count": 2}, {"count": 3}]
    assert report["details"] == {"count": 3}


def test_git_dirty_reports_untracked_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setattr(perf_benchmark, "PROJECT_ROOT", tmp_path)
    assert perf_benchmark._git_dirty() is False
    (tmp_path / "new.py").write_text("pass", encoding="utf-8")
    assert perf_benchmark._git_dirty() is True

def test_catalog_benchmark_smoke() -> None:
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"catalog"},
        include_jobs=False,
        include_browser=False,
    )
    assert report["schema_version"] == 1
    assert report["profile"] == "quick"
    assert len(report["results"]) == 1
    result = report["results"][0]
    assert result["name"] == "tool_catalog"
    assert result["status"] == "ok"
    expected_tool_count = len(asyncio.run(create_server().list_tools()))
    assert result["details"]["tool_count"] == expected_tool_count
    assert result["details"]["catalog_json_bytes"] > 10_000


def test_catalog_benchmark_uses_complete_wire_tool_models() -> None:
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"catalog"},
        include_jobs=False,
        include_browser=False,
    )
    result = report["results"][0]
    tools = asyncio.run(create_server().list_tools())
    wire_catalog = [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]
    expected = len(json.dumps(wire_catalog, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    assert result["details"]["catalog_json_bytes"] == expected
    expected_output_bytes = sum(
        len(json.dumps(tool["outputSchema"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for tool in wire_catalog if "outputSchema" in tool
    )
    assert 0 < expected_output_bytes < expected
    assert result["details"]["output_schema_json_bytes"] == expected_output_bytes


def test_resilience_benchmarks_cover_recovery_uia_and_workflow(tmp_path: Path) -> None:
    recovery = _recovery_pagination_once(tmp_path / "recovery", count=20)
    uia = _uia_traversal_once(nodes=20)
    workflow = _workflow_checkpoint_once(tmp_path / "workflow", steps=5)
    assert recovery["total_count"] == 20
    assert recovery["handles_created"] == 20
    assert recovery["page_count"] == 20
    assert uia == {"nodes": 20, "matches": 20, "page_count": 20}
    assert workflow["state"] == "completed"


def test_workflow_scale_benchmark_helpers_cover_release_gates(tmp_path: Path) -> None:
    store, target = _prepare_workflow_history_fixture(tmp_path / "history", rows=100, queued=10)

    started = _workflow_start_once(store)
    status = _workflow_status_once(store, target)
    reopened = _workflow_store_reopen_once(store.path)
    queue = _workflow_queue_once(store)
    health = _workflow_health_once(store)
    executed = _workflow_execute_read_once(store, tmp_path / "ready.txt")
    lease = _workflow_lease_renew_once(store)
    density = _workflow_db_density_once(store, 100)

    assert started["state"] == "queued"
    assert status["state"] == "completed"
    assert status["step_count"] == 1
    assert reopened["workflow_total"] >= 100
    assert reopened["operation_total"] >= 100
    assert reopened["event_total"] >= 100
    assert reopened["workflow_db_bytes"] > 0
    assert queue["total_count"] >= 10
    assert health["workflow_total"] >= 100
    assert health["operation_total"] >= 100
    assert health["event_total"] >= 100
    assert executed["state"] == "completed"
    assert lease["heartbeat_interval_sec"] == 10.0
    assert lease["configured_writes_per_minute"] == 6.0
    assert density["bytes_per_workflow"] > 0


def test_output_benchmark_measures_current_default_inline_behavior() -> None:
    result = _output_once(2 * MiB)
    assert result["delivery"] == "inline"
    assert result["response_json_bytes"] > 2 * MiB


def test_sampler_includes_descendant_processes() -> None:
    def child_case() -> dict[str, int]:
        completed = subprocess.run(
            [sys.executable, "-c", "import time; payload=bytearray(20_000_000); time.sleep(0.2)"],
            check=False,
        )
        return {"exit_code": completed.returncode}

    result = measure("child-tree", child_case, 1)
    assert result["status"] == "ok"
    assert result["rss_scope"] == "process_tree"
    assert result["peak_processes"] >= 2


def test_launcher_benchmark_executes_real_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        captured.extend(command)
        return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _launcher_validation_once() == {"exit_code": 0}
    if os.name == "nt":
        assert captured[:4] == ["cmd.exe", "/d", "/s", "/c"]
        assert Path(captured[4]) == Path(__file__).resolve().parents[1] / "START_MCP.bat"
    else:
        assert captured == [str(Path(__file__).resolve().parents[1] / "start_mcp.sh")]


def test_project_lookup_benchmark_exercises_real_tool(tmp_path: Path) -> None:
    _prepare_python_fixture(tmp_path, 5)
    result = _project_lookup_once(tmp_path, 5)
    assert result["files"] == 5
    assert result["total_count"] == 1


def test_search_benchmark_reports_exact_streaming_and_snapshot_pagination() -> None:
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"search"},
        include_jobs=False,
        include_browser=False,
    )
    results = {item["name"]: item for item in report["results"]}
    exact = results["name_search_1000_files"]
    streaming = results["name_search_streaming_first_page_1000_files"]
    snapshot_build = results["name_search_snapshot_build_1000_files"]
    snapshot_page2 = results["name_search_snapshot_page2_1000_files"]

    assert exact["status"] == "ok"
    assert exact["details"]["matches"] == 1
    assert streaming["status"] == "ok"
    assert streaming["details"]["matches_returned"] == 50
    assert streaming["details"]["has_more"] is True
    assert streaming["details"]["scanned_files"] == 51
    assert snapshot_build["status"] == "ok"
    assert snapshot_build["details"]["page_two_items"] == 50
    assert snapshot_build["details"]["snapshot_bytes"] > 0
    assert snapshot_page2["status"] == "ok"
    assert snapshot_page2["details"]["matches_returned"] == 50
    assert snapshot_page2["details"]["scanned_files"] == 0


def test_job_wait_benchmark_covers_change_and_timeout_paths(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    changed = _job_wait_change_once(store, waiters=4)
    timed_out = _job_wait_timeout_once(store, timeout=0.05)

    assert changed["waiters"] == 4
    assert changed["observed_version"] == 2
    assert changed["wake_latency_ms"] >= 0
    assert changed["wait_selects"] >= 1
    assert changed["wait_window_ms"] > 0
    assert changed["db_queries_per_minute"] > 0
    assert timed_out["observed_version"] == 1
    assert timed_out["elapsed_ms"] >= 40


def test_stale_benchmark_temp_cleanup_is_age_bounded(tmp_path: Path) -> None:
    stale = tmp_path / "stale"
    recent = tmp_path / "recent"
    stale.mkdir()
    recent.mkdir()
    (stale / ".active.lock").touch()
    (recent / ".active.lock").touch()
    os.utime(stale, (1, 1))
    os.utime(recent, (950, 950))
    removed = _cleanup_stale_temp_roots(tmp_path, now=1_000, max_age_sec=100)
    assert removed == 1
    assert stale.exists() is False
    assert recent.is_dir()


def test_stale_benchmark_cleanup_recovers_half_deleted_staging(tmp_path: Path) -> None:
    staging = tmp_path / (".gc-" + "a" * 32)
    staging.mkdir()
    (staging / "leftover").write_text("crash")
    assert _cleanup_stale_temp_roots(tmp_path, now=1_000, max_age_sec=100) == 1
    assert not staging.exists()


def test_completed_benchmark_temporary_root_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    with perf_benchmark._temporary_root("complete") as directory:
        path = Path(directory)
        assert (path / ".active.lock").is_file()
        (path / "intermediate.json").write_text("temporary")
    assert not path.exists()


def test_stale_benchmark_cleanup_refuses_symlinked_root(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim"
    victim.mkdir()
    (victim / ".active.lock").touch()
    (victim / "valuable").write_text("keep")
    os.utime(victim, (1, 1))
    linked_root = tmp_path / "linked-root"
    _symlink_or_skip(linked_root, outside, target_is_directory=True)
    assert _cleanup_stale_temp_roots(linked_root, now=1_000, max_age_sec=100) == 0
    assert (victim / "valuable").read_text() == "keep"


def test_stale_benchmark_cleanup_refuses_symlinked_state_parent(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    root = outside / "benchmarks" / "tmp"
    victim = root / "victim"
    victim.mkdir(parents=True)
    (victim / ".active.lock").touch()
    (victim / "valuable").write_text("keep")
    os.utime(victim, (1, 1))
    link = tmp_path / ".agent_state"
    _symlink_or_skip(link, outside, target_is_directory=True)
    assert _cleanup_stale_temp_roots(link / "benchmarks" / "tmp", now=1_000, max_age_sec=100) == 0
    assert (victim / "valuable").read_text() == "keep"


def test_default_benchmark_reports_have_distinct_paths_within_one_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    assert perf_benchmark._default_output() != perf_benchmark._default_output()


def test_failed_report_publish_preserves_previous_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    output = tmp_path / "report.json"
    output.write_text("previous complete report")
    monkeypatch.setattr(perf_benchmark, "run_benchmarks", lambda **kwargs: {"results": []})

    def interrupted_replace(source: Path, destination: Path) -> None:
        if destination == output:
            raise OSError("simulated publish failure")
        raise AssertionError("unexpected replacement")

    monkeypatch.setattr(perf_benchmark.os, "replace", interrupted_replace)
    with pytest.raises(OSError, match="publish failure"):
        perf_benchmark.main(["--output", str(output)])
    assert output.read_text() == "previous complete report"
    assert list(tmp_path.glob("*.tmp")) == []


def test_managed_benchmark_reports_expire_but_explicit_outputs_remain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    managed = perf_benchmark._default_output()
    managed.parent.mkdir(parents=True)
    managed.write_text("old report")
    os.utime(managed, (1, 1))
    explicit = tmp_path / "benchmarks" / "custom-report.json"
    explicit.write_text("user report")
    os.utime(explicit, (1, 1))
    assert perf_benchmark._cleanup_managed_reports(now=40 * 86_400) == 1
    assert not managed.exists()
    assert explicit.read_text() == "user report"
    assert perf_benchmark._cleanup_managed_reports(now=40 * 86_400) == 0


def test_managed_benchmark_reports_keep_recent_and_reject_linked_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=outside))
    recent = perf_benchmark._default_output()
    recent.parent.mkdir(parents=True)
    recent.write_text("recent")
    os.utime(recent, (40 * 86_400 - 100, 40 * 86_400 - 100))
    assert perf_benchmark._cleanup_managed_reports(now=40 * 86_400) == 0
    assert recent.exists()

    linked = tmp_path / "linked"
    _symlink_or_skip(linked, outside, target_is_directory=True)
    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=linked))
    assert perf_benchmark._cleanup_managed_reports(now=100 * 86_400) == 0
    assert recent.read_text() == "recent"


def test_managed_benchmark_reports_have_count_and_byte_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    files = [perf_benchmark._default_output() for _ in range(4)]
    files[0].parent.mkdir(parents=True)
    for index, path in enumerate(files):
        path.write_text("x" * 10)
        os.utime(path, (index + 1, index + 1))
    assert perf_benchmark._cleanup_managed_reports(
        now=3 * 86_400, max_count=2, max_bytes=20,
    ) == 2
    assert [path.exists() for path in files] == [False, False, True, True]


def test_managed_report_startup_sweep_and_active_publish_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.file_lock import exclusive_file_lock
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    stale = perf_benchmark._default_output()
    stale.parent.mkdir(parents=True)
    stale.write_text("crashed prior run")
    os.utime(stale, (1, 1))
    monkeypatch.setattr(perf_benchmark, "run_benchmarks", lambda **kwargs: {"results": []})

    assert perf_benchmark.main([]) == 0
    assert not stale.exists()
    reports = list(stale.parent.glob("benchmark-*.json"))
    assert len(reports) == 1
    assert reports[0].read_text().startswith("{")

    import threading

    removed: list[int] = []
    with exclusive_file_lock(stale.parent / ".retention.lock"):
        pending = perf_benchmark._default_output()
        thread = threading.Thread(
            target=lambda: removed.append(perf_benchmark._cleanup_managed_reports()),
        )
        thread.start()
        pending.write_text("publishing")
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert removed == [0]
    assert pending.read_text() == "publishing"


def test_managed_report_cleanup_does_not_follow_report_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    name = perf_benchmark._default_output()
    name.parent.mkdir(parents=True)
    outside = tmp_path / "valuable.json"
    outside.write_text("keep")
    _symlink_or_skip(name, outside)
    assert perf_benchmark._cleanup_managed_reports(now=100 * 86_400) == 0
    assert name.is_symlink()
    assert outside.read_text() == "keep"


def test_managed_report_cleanup_reclaims_only_stale_regular_temporary_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import perf_benchmark

    monkeypatch.setattr(perf_benchmark, "SETTINGS", SimpleNamespace(state_dir=tmp_path))
    report = perf_benchmark._default_output()
    report.parent.mkdir(parents=True)
    stale = report.parent / f".{report.name}.abc123.tmp"
    recent = report.parent / f".{report.name}.def456.tmp"
    unrelated = report.parent / ".custom-report.json.abc123.tmp"
    outside = tmp_path / "outside"
    outside.write_text("important")
    linked = report.parent / f".{report.name}.linked.tmp"
    for path in (stale, recent, unrelated):
        path.write_text("partial")
    _symlink_or_skip(linked, outside)
    os.utime(stale, (1, 1))
    os.utime(recent, (2 * 86_400 - 100, 2 * 86_400 - 100))
    assert perf_benchmark._cleanup_managed_reports(now=2 * 86_400) == 1
    assert not stale.exists()
    assert recent.exists() and unrelated.exists() and linked.is_symlink()
    assert outside.read_text() == "important"


def test_stale_benchmark_cleanup_preserves_active_work_and_external_links(tmp_path: Path) -> None:
    from core.file_lock import exclusive_file_lock

    active = tmp_path / "active"
    crashed = tmp_path / "crashed"
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    for directory in (active, crashed, outside):
        directory.mkdir()
    (outside / "valuable.txt").write_text("keep")
    _symlink_or_skip(tmp_path / "linked", outside, target_is_directory=True)
    for directory in (active, crashed):
        (directory / ".active.lock").touch()
        (directory / "state.txt").write_text("data")
        os.utime(directory, (1, 1))

    with exclusive_file_lock(active / ".active.lock"):
        removed = _cleanup_stale_temp_roots(tmp_path, now=1_000, max_age_sec=100)
        assert removed == 1
        assert (active / "state.txt").exists()
        assert not crashed.exists()
        assert (outside / "valuable.txt").read_text() == "keep"
        assert (tmp_path / "linked").is_symlink()
    assert _cleanup_stale_temp_roots(tmp_path, now=1_000, max_age_sec=100) == 1
    assert not active.exists()
    assert _cleanup_stale_temp_roots(tmp_path, now=1_000, max_age_sec=100) == 0


def test_audit_benchmark_preserves_all_records_and_reports_caller_latency(tmp_path: Path) -> None:
    legacy = _audit_legacy_sync_once(tmp_path / "legacy.jsonl", events=200, threads=4)
    batched = _audit_batched_once(tmp_path / "batched.jsonl", events=200, threads=4)

    assert legacy["lines"] == 200
    assert batched["lines"] == 200
    assert legacy["bytes"] == batched["bytes"]
    assert legacy["caller_p95_ms"] >= 0
    assert batched["caller_p95_ms"] >= 0
    assert batched["batch_size"] >= 1
    assert batched["queue_max"] >= 64


def test_audit_suite_is_available_through_benchmark_runner() -> None:
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"audit"},
        include_jobs=False,
        include_browser=False,
    )
    results = {item["name"]: item for item in report["results"]}
    assert set(results) == {
        "audit_legacy_sync_2000_t1",
        "audit_batched_2000_t1",
        "audit_legacy_sync_2000_t8",
        "audit_batched_2000_t8",
    }
    assert all(item["status"] == "ok" for item in results.values())
    assert all(item["details"]["lines"] == 2_000 for item in results.values())


def test_backup_inventory_reports_dedup_savings_and_gate(tmp_path: Path) -> None:
    (tmp_path / "a.bak").write_bytes(b"same")
    (tmp_path / "b.bak").write_bytes(b"same")
    (tmp_path / "c.bak").write_bytes(b"different")

    result = _backup_inventory_once(tmp_path)

    assert result["files"] == 3
    assert result["unique_hashes"] == 2
    assert result["duplicate_files"] == 1
    assert result["dedup_savings_bytes"] == 4
    assert result["dedup_gate_pass"] is False


def test_backup_retention_benchmark_enforces_age_and_quota(tmp_path: Path) -> None:
    result = _backup_retention_once(tmp_path / "fixture", files=40)

    assert result["fixture_files"] == 40
    assert result["removed_for_age"] == 20
    assert result["removed_for_quota"] > 0
    assert result["quota_satisfied"] is True
    assert result["remaining_bytes"] <= 40 * 2_048 // 4


def test_backup_suite_is_available_through_benchmark_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import scripts.perf_benchmark as perf

    monkeypatch.setattr(perf, "SETTINGS", SimpleNamespace(backup_dir=tmp_path, state_dir=tmp_path / "state"))
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"backups"},
        include_jobs=False,
        include_browser=False,
    )
    results = {item["name"]: item for item in report["results"]}
    assert set(results) == {"backup_inventory", "backup_retention_500_files"}
    assert all(item["status"] == "ok" for item in results.values())


def test_retention_benchmark_helpers_cover_artifacts_and_jobs(tmp_path: Path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    artifacts_dir.mkdir()
    (artifacts_dir / "a.bin").write_bytes(b"123")
    inventory = _artifact_inventory_once(artifacts_dir)
    assert inventory["files"] == 1
    assert inventory["bytes"] == 3

    artifact_result = _artifact_retention_once(tmp_path / "artifact-fixture", files=40)
    assert artifact_result["removed_for_age"] == 20
    assert artifact_result["remaining_files"] <= 10
    assert artifact_result["quota_satisfied"] is True

    job_root = tmp_path / "job-fixture"
    job_result = _job_history_retention_once(job_root, rows=40)
    assert job_result["removed_for_age"] == 20
    assert job_result["active_rows_remaining"] == 3
    assert job_result["remaining_terminal_rows"] <= 10
    assert job_result["quota_satisfied"] is True
    job_inventory = _job_history_inventory_once(job_root / "jobs.sqlite3")
    assert job_inventory["active_rows"] == 3


def test_retention_suite_is_available_through_benchmark_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import scripts.perf_benchmark as perf

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    monkeypatch.setattr(perf, "SETTINGS", SimpleNamespace(state_dir=state_dir))
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"retention"},
        include_jobs=False,
        include_browser=False,
    )
    results = {item["name"]: item for item in report["results"]}
    assert set(results) == {
        "artifact_inventory",
        "job_history_inventory",
        "artifact_retention_1000_files",
        "job_history_retention_500_rows",
    }
    assert all(item["status"] == "ok" for item in results.values())


def test_extension_benchmark_helpers_cover_scenarios(tmp_path: Path) -> None:
    from scripts.perf_benchmark import (
        _extension_1_health_snapshot_once,
        _extension_baseline_disabled_once,
        _extension_baseline_empty_config_once,
        _extension_bounded_resources_once,
    )

    disabled = _extension_baseline_disabled_once()
    assert disabled["configured_count"] == 0
    assert disabled["error_code"] is None

    empty = _extension_baseline_empty_config_once(tmp_path / "empty")
    assert empty["configured_count"] == 0
    assert empty["catalog_tools"] == 0

    health = _extension_1_health_snapshot_once(tmp_path / "health")
    assert health["configured_count"] == 1
    assert health["health_keys"] > 0

    bounded = _extension_bounded_resources_once(tmp_path / "bounded")
    assert bounded["stderr_bounded"] is True
    assert bounded["journal_quota_bounded"] is True
    assert bounded["unresolved_operations"] == 128


def test_extensions_suite_is_available_through_benchmark_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import scripts.perf_benchmark as perf
    from core.extensions.models import LIMITS

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    monkeypatch.setattr(perf, "SETTINGS", SimpleNamespace(state_dir=state_dir, backup_dir=tmp_path / "backup", extensions_enabled=False))
    report = run_benchmarks(
        profile="quick",
        runs=1,
        suites={"extensions"},
        include_jobs=False,
        include_browser=False,
    )
    results = {item["name"]: item for item in report["results"]}
    expected_names = {
        "extensions_baseline_disabled",
        "extensions_baseline_empty_config",
        "extensions_1_valid_startup_list",
        "extensions_1_call_roundtrip",
        "extensions_1_health_snapshot",
        "extensions_1_parallel_startup",
        "extensions_2_parallel_startup",
        "extensions_fault_isolation",
        "extensions_bounded_resources",
    }
    assert expected_names <= set(results)
    assert all(item["status"] == "ok" for item in results.values())
    assert "extension_caps" in report
    assert report["extension_caps"]["configured"] == LIMITS.configured
    assert report["extension_caps"]["enabled"] == LIMITS.enabled
    assert report["extension_caps"]["total_tools"] == LIMITS.total_tools
    assert report["extension_caps"]["unresolved_operations"] == LIMITS.unresolved_operations
