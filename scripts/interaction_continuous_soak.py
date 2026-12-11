"""Dedicated continuous native soak. No restart, resume, or synthetic duration credit."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import uuid
from itertools import pairwise
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# Four actions per cycle, at most 800 receipts in the same live engine.
# The existing 1024 live-receipt bound is deliberately not changed.
MAX_CYCLES = 200
HEARTBEAT_SECONDS = 10
SPLIT_RESOURCE_KEYS = ('root_rss_bytes', 'root_handles', 'root_cpu_seconds')


def append_event(path: Path, **event: Any) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"wall_time": time.time(), **event}, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def resources() -> dict[str, int | float]:
    import psutil

    process = psutil.Process()
    children = process.children(recursive=True)
    # Sample the root once, then aggregate live descendants separately.
    root_rss = process.memory_info().rss
    root_times = process.cpu_times()
    root_cpu = root_times.user + root_times.system
    root_handles = process.num_handles() if sys.platform == "win32" else 0
    rss, handles, live_children = root_rss, root_handles, 0
    cpu = root_cpu
    for item in children:
        try:
            memory = item.memory_info().rss
            times = item.cpu_times()
            count = item.num_handles() if sys.platform == "win32" else 0
        except psutil.NoSuchProcess:
            continue
        rss += memory
        handles += count
        cpu += times.user + times.system
        live_children += 1
    return {"tree_rss_bytes": rss, "children": live_children, "threads": process.num_threads(),
            "tree_handles": handles, "tree_cpu_seconds": cpu, "root_rss_bytes": root_rss,
            "root_handles": root_handles, "root_cpu_seconds": root_cpu}


def child_generations() -> set[tuple[int, float]]:
    import psutil

    result = set()
    for child in psutil.Process().children(recursive=True):
        try:
            result.add((child.pid, child.create_time()))
        except psutil.NoSuchProcess:
            continue
    return result


def resource_summary(cycles: list[dict[str, Any]], heartbeats: list[dict[str, Any]]) -> dict[str, Any]:
    # Read evidence only after the measured engine lifetime. Accumulating
    # heartbeats in memory would itself bias the observed memory slope.
    if len(cycles) < 2 or not heartbeats:
        raise ValueError("Missing resource trend samples")
    hours = [row["elapsed_seconds"] / 3600 for row in cycles]
    if any(b <= a for a, b in pairwise(hours)):
        raise ValueError("Post-cycle samples must have increasing monotonic time")
    rows = cycles + heartbeats
    result: dict[str, Any] = {
        "post_cycle_samples": len(cycles), "heartbeat_samples": len(heartbeats),
        "peak_sampled_tree_rss_bytes": max(row["tree_rss_bytes"] for row in rows),
        "peak_sampled_children": max(row["children"] for row in rows),
        "peak_sampled_tree_handles": max(row["tree_handles"] for row in rows),
        "peak_sampled_root_threads": max(row["threads"] for row in rows),
        "peak_sampled_live_tree_cpu_seconds": max(row["tree_cpu_seconds"] for row in rows),
        "post_cycle_rss_slope_bytes_per_hour": statistics.linear_regression(
            hours, [row["tree_rss_bytes"] for row in cycles]).slope,
        "post_cycle_handle_slope_per_hour": statistics.linear_regression(
            hours, [row["tree_handles"] for row in cycles]).slope,
        "scope": "sampled live process tree; CPU counters exclude exited children; slopes are evidence, not proof of no leaks",
    }

    present = any(key in row for row in rows for key in SPLIT_RESOURCE_KEYS)
    if present:
        pairs = (("root_rss_bytes", "tree_rss_bytes"), ("root_handles", "tree_handles"),
                 ("root_cpu_seconds", "tree_cpu_seconds"))
        if any(root not in row or not 0 <= row[root] <= row[tree]
               for row in rows for root, tree in pairs):
            raise ValueError("Missing or inconsistent split resource samples")
        result["peak_sampled_root_handles"] = max(row["root_handles"] for row in rows)
        result["peak_sampled_root_rss_bytes"] = max(row["root_rss_bytes"] for row in rows)
        for key, tree, unit in (("root_handles", "tree_handles", "handle"),
                                ("root_rss_bytes", "tree_rss_bytes", "rss")):
            suffix = "bytes_per_hour" if unit == "rss" else "per_hour"
            root_values = [row[key] for row in cycles]
            child_values = [row[tree] - row[key] for row in cycles]
            result[f"post_cycle_root_{unit}_slope_{suffix}"] = statistics.linear_regression(hours, root_values).slope
            result[f"post_cycle_child_{unit}_slope_{suffix}"] = statistics.linear_regression(hours, child_values).slope
            warm = len(cycles) // 10
            if warm and len(cycles) - warm >= 2:
                result[f"post_warmup_root_{unit}_slope_{suffix}"] = statistics.linear_regression(
                    hours[warm:], root_values[warm:]).slope
                result[f"post_warmup_child_{unit}_slope_{suffix}"] = statistics.linear_regression(
                    hours[warm:], child_values[warm:]).slope
        result["split_metrics"] = True
    return result


def _bounded_code(value: str) -> str:
    return value if len(value) <= 100 and value.isascii() and value.replace("_", "").isalnum() else "unclassified"


async def desktop_cycle(engine: Any, executable: Path, output: Path, seed: str) -> None:
    from core.errors import ToolError
    from core.interaction.actions import ActionRequest, Expectation, Verb
    from core.interaction.models import DesktopLaunch, Locator
    from tools.desktop import interaction_worker
    from tools.desktop.interaction_adapter import DesktopBinding

    title = "CP continuous soak " + uuid.uuid4().hex
    ref = await engine.open("benchmark", DesktopLaunch(executable=str(executable),
                            argv=(title, str(output)), window_title=title, timeout_sec=20))
    binding = engine._surfaces[ref.surface_id].binding
    try:
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            raise RuntimeError("Owned fixture identity is unavailable")
        locator = Locator(role="textbox", name="Fixture input")
        actions: tuple[tuple[Verb, Locator, str | None, Expectation], ...] = (
            ("fill", locator, seed, Expectation(locator=locator, property="value", equals=seed)),
            ("click", Locator(role="button", name="Apply fixture"), None,
             Expectation(locator=Locator(role="text", name="Applied: " + seed),
                         property="name", equals="Applied: " + seed)),
        )
        worker_error: str | None = None
        original_call = interaction_worker.call_worker

        def observed_call(call: Any, **kwargs: Any) -> Any:
            nonlocal worker_error
            try:
                return original_call(call, **kwargs)
            except ToolError as exc:
                worker_error = _bounded_code(exc.code)
                raise

        for verb, loc, value, predicate in actions:
            snapshot = await engine.observe("benchmark", ref)
            if snapshot.truncated:
                raise RuntimeError("Soak fixture observation was truncated")
            target = await engine.find("benchmark", ref, snapshot.snapshot_id, loc)
            request = ActionRequest(request_id=uuid.uuid4().hex, target=target, verb=verb,
                                    value=value, expected=predicate, timeout_sec=15)
            await engine.approve("benchmark", request)
            worker_error = None
            # This dedicated fixture has one action in flight. Observe the
            # existing worker rejection before the durable receipt summarizes it.
            with patch.object(interaction_worker, "call_worker", observed_call):
                receipt = await engine.act("benchmark", request)
            if receipt.outcome != "verified":
                effect_matches: bool | None = False
                try:
                    if output.is_file():
                        with output.open("rb") as stream:
                            effect_matches = stream.read(4097).decode("utf-8-sig") == seed
                except (OSError, UnicodeError):
                    effect_matches = None
                append_event(output.parent / "events.jsonl", kind="desktop_failure",
                             verb=verb, outcome=receipt.outcome, evidence=_bounded_code(receipt.evidence),
                             ledger_state=receipt.ledger_state, route=receipt.route,
                             elapsed_ms=receipt.elapsed_ms, retry_allowed=receipt.retry_allowed,
                             worker_error=worker_error, effect_matches=effect_matches)
                raise RuntimeError("Desktop effect was not verified; no retry")
        if output.read_text(encoding="utf-8-sig") != seed:
            raise RuntimeError("Independent desktop effect differs")
    finally:
        await engine.close("benchmark", ref)
    if binding.owned.poll() is None:
        raise RuntimeError("Owned desktop fixture did not exit")


async def run(output: Path, duration: int, executable: Path, backend: str) -> dict[str, Any]:
    from core.interaction.native import native_engine
    from core.native_acceleration import native_backend_status, native_kernels
    from core.recovery import OPERATION_RECOVERY
    from scripts.interaction_backend_benchmark import loopback_server
    from scripts.interaction_benchmark import Handler, unified
    from tools.browser.manager import MANAGER

    expected_selection = "rust" if backend == "rust" else "python"
    native_kernels()
    if native_backend_status()["selected"] != expected_selection:
        raise RuntimeError("Requested strict backend did not initialize")
    journal = output / "events.jsonl"
    baseline_children = child_generations()
    Handler.events.clear()
    server = loopback_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(output / "recovery.jsonl", uuid.uuid4().hex)
    completed = 0
    elapsed = 0.0
    try:
        async with native_engine() as engine:
            start = time.monotonic()
            wall_start = time.time()
            prior_mono = start
            prior_wall = wall_start
            stop = asyncio.Event()
            discontinuity = asyncio.Event()

            async def monitor() -> None:
                nonlocal prior_mono, prior_wall
                while not stop.is_set():
                    now, wall = time.monotonic(), time.time()
                    if now - prior_mono > 3 * HEARTBEAT_SECONDS or abs((wall - prior_wall) - (now - prior_mono)) > 5:
                        discontinuity.set()
                        raise RuntimeError("Continuity interrupted by scheduling gap or clock discontinuity")
                    prior_mono, prior_wall = now, wall
                    append_event(journal, kind="heartbeat", elapsed_seconds=now - start, **resources())
                    try:
                        await asyncio.wait_for(stop.wait(), HEARTBEAT_SECONDS)
                    except TimeoutError:
                        continue

            async def workload() -> None:
                nonlocal completed, elapsed
                for index in range(MAX_CYCLES):
                    # An even cadence spans the full duration in one engine.
                    due = start + duration * index / MAX_CYCLES
                    await asyncio.sleep(max(0, due - time.monotonic()))
                    if discontinuity.is_set():
                        raise RuntimeError("Interrupted soak cannot continue")
                    seed = "soak-" + uuid.uuid4().hex
                    before = len(Handler.events)
                    await unified(engine, f"http://127.0.0.1:{server.server_port}/", seed)
                    if Handler.events[before:] != [seed.encode()]:
                        raise RuntimeError("Independent browser effect differs or duplicates")
                    await desktop_cycle(engine, executable, output / f"effect-{index:03d}.txt", seed)
                    if engine._surfaces or (await MANAGER.stats())["active_sessions"] != 0:
                        raise RuntimeError("Live surface or browser session leaked")
                    completed += 1
                    append_event(journal, kind="cycle", index=index, verified_actions=4,
                                 elapsed_seconds=time.monotonic() - start, **resources())
                await asyncio.sleep(max(0, start + duration - time.monotonic()))
                elapsed = time.monotonic() - start
                if elapsed < duration or discontinuity.is_set() or abs((time.time() - wall_start) - elapsed) > 5:
                    raise RuntimeError("Continuous duration was not established")
                stop.set()

            async with asyncio.TaskGroup() as group:
                group.create_task(monitor())
                group.create_task(workload())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("Loopback fixture did not stop")
    remaining = child_generations() - baseline_children
    if remaining:
        raise RuntimeError("New child process generations remained after soak cleanup")
    with journal.open(encoding="utf-8") as stream:
        samples = [json.loads(line) for line in stream]
    trend = resource_summary([row for row in samples if row["kind"] == "cycle"],
                             [row for row in samples if row["kind"] == "heartbeat"])
    return {"duration_seconds": elapsed, "cycles": completed, "verified_actions": completed * 4,
            "backend": native_backend_status(), "cleanup": True, "new_child_generations": 0, "resources": trend}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-native", action="store_true", required=True)
    parser.add_argument("--dedicated-windows-host", action="store_true", required=True)
    parser.add_argument("--duration-hours", type=int, choices=(1, 24, 72), required=True)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.name != "nt":
        raise RuntimeError("Browser plus desktop soak requires a dedicated Windows host")
    if os.getenv("PYTHONOPTIMIZE") or not __debug__:
        raise RuntimeError("Run without optimized assertions")
    output = args.output.resolve()
    # Evidence is deliberately outside the checkout.
    if output.is_relative_to(ROOT):
        raise ValueError("Output must be outside the source checkout")
    for key in list(os.environ):
        if key.startswith(("MCP_", "COMPUTERPILOT_")):
            del os.environ[key]
    os.environ.update(MCP_RUNTIME_STATE_DIR=str(output / "state"), MCP_RUNTIME_MEMORY_DIR=str(output / "memory"),
                      MCP_STATE_DIR=str(output / "tunnel-state"), MCP_AUTHORITY_MODE="split",
                      MCP_EXTENSIONS_ENABLED="0", MCP_NATIVE_BACKEND=args.backend)
    from scripts.interaction_acceptance import fingerprint
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_physical import require_default_desktop

    if windows_session_id(os.getpid()) == 0:
        raise RuntimeError("An interactive Windows test session is required")
    require_default_desktop()

    identity = fingerprint()
    if not identity["clean"]:
        raise RuntimeError("Continuous soak requires clean immutable source")
    output.mkdir(parents=False, exist_ok=False)
    append_event(output / "events.jsonl", kind="start", source=identity, duration_hours=args.duration_hours, resource_schema=2)
    try:
        fixture = output / "fixture.exe"
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll",
                        "/r:System.Drawing.dll", f"/out:{fixture}", str(ROOT / "tests/fixtures/interaction_winforms.cs")],
                       check=True, capture_output=True, timeout=30)
        result = asyncio.run(run(output, args.duration_hours * 3600, fixture, args.backend))
        if fingerprint() != identity:
            raise RuntimeError("Source changed during soak")
        append_event(output / "events.jsonl", kind="complete", source=identity, resource_schema=2, **result)
    except BaseException as exc:
        # Keep partial evidence and never turn interruption into a completed run.
        append_event(output / "events.jsonl", kind="incomplete", error_type=type(exc).__name__)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
