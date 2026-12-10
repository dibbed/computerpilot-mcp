"""Paired actual owned browser/WinForms workload for unqualified read-only kernels.

No candidate is used to authorize an effect. Existing legacy Rust mode is
held constant in both arms. The existing strict Python-vs-Rust benchmark
remains a separate acceptance requirement.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

ROOT = Path(__file__).resolve().parents[1]
T = TypeVar("T")


async def bounded(call: Callable[[], T]) -> T:
    from core.interaction.concurrency import await_settled

    # Sequential batches; cancellation drains an already running pure
    # computation. No parallel queue, authority, or fake preemptive timeout.
    return await asyncio.wait_for(await_settled(asyncio.create_task(asyncio.to_thread(call))), timeout=30)


def append(path: Path, payload: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


async def exercise(engine: Any, args: argparse.Namespace, executable: Path, url: str, seed: str,
                   target_dir: Path, mode: str) -> tuple[dict[str, Any], list[tuple[Any, ...]]]:
    from core.interaction.actions import ActionRequest, Expectation
    from core.interaction.delta import make_delta
    from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
    from core.interaction.native_candidates import experimental_make_delta, experimental_page_observation
    from core.interaction.query import page_observation

    owner = "qualification"
    browser = args.workload == "browser"
    query = experimental_page_observation if mode == "candidate" and args.candidate in {"locator", "all-context"} else page_observation
    diff = experimental_make_delta if mode == "candidate" and args.candidate in {"delta", "all-context"} else make_delta
    output = target_dir / "effect.txt"
    title = "CP candidate qualification " + uuid.uuid4().hex
    request = BrowserOpen(url=url) if browser else DesktopLaunch(
        executable=str(executable), argv=(title, str(output)), window_title=title, timeout_sec=20,
    )
    ref = await engine.open(owner, request)
    checks: list[tuple[Any, ...]] = []
    observed_ns = computation_ns = 0
    snapshots = []
    try:
        started = time.perf_counter_ns()
        first = await engine.observe(owner, ref)
        observed_ns += time.perf_counter_ns() - started
        snapshots.append(first)
        if first.truncated:
            raise RuntimeError("Owned fixture observation is truncated")
        input_locator = Locator(role="textbox", name="Name" if browser else "Fixture input")
        for locator in (input_locator, Locator(role="button"), Locator(visible=True)):
            started = time.perf_counter_ns()
            page = await bounded(partial(query, first, locator))
            computation_ns += time.perf_counter_ns() - started
            checks.append(("page", first, locator, page))
        # Never pass candidate output to the authoritative find/approval path.
        target = await engine.find(owner, ref, first.snapshot_id, input_locator)
        fill = ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb="fill", value=seed,
            expected=Expectation(locator=Locator(label="Name") if browser else input_locator, property="value", equals=seed),
            timeout_sec=15,
        )
        await engine.approve(owner, fill)
        if (await engine.act(owner, fill)).outcome != "verified":
            raise RuntimeError("Fixture fill not verified; no retry")
        started = time.perf_counter_ns()
        second = await engine.observe(owner, ref)
        observed_ns += time.perf_counter_ns() - started
        snapshots.append(second)
        if second.truncated:
            raise RuntimeError("Owned fixture observation is truncated")
        started = time.perf_counter_ns()
        delta = await bounded(partial(diff, first, second))
        computation_ns += time.perf_counter_ns() - started
        checks.append(("delta", first, second, delta))
        button_locator = Locator(role="button", name="Submit" if browser else "Apply fixture")
        started = time.perf_counter_ns()
        page = await bounded(partial(query, second, button_locator))
        computation_ns += time.perf_counter_ns() - started
        checks.append(("page", second, button_locator, page))
        target = await engine.find(owner, ref, second.snapshot_id, button_locator)
        effect = ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="result") if browser else Locator(role="text", name="Applied: " + seed),
                                 property="text" if browser else "name", equals=("Verified: " if browser else "Applied: ") + seed),
            timeout_sec=15,
        )
        await engine.approve(owner, effect)
        if (await engine.act(owner, effect)).outcome != "verified":
            raise RuntimeError("Fixture effect not verified; no retry")
        if not browser and output.read_text(encoding="utf-8-sig") != seed:
            raise RuntimeError("Independent desktop effect differs")
        full_bytes = sum(len(s.model_dump_json().encode("utf-8")) for s in snapshots)
        update_bytes = len((delta if delta is not None else second).model_dump_json().encode("utf-8"))
        context_bytes = len(first.model_dump_json().encode("utf-8")) + update_bytes
        return ({"observe_ns": observed_ns, "candidate_or_reference_context_ns": computation_ns,
                 "snapshot_bytes": full_bytes, "context_update_bytes": update_bytes,
                 "full_context_model_json_bytes": full_bytes, "delta_context_model_json_bytes": context_bytes,
                 "context_byte_reduction_percent": 100 * (full_bytes - context_bytes) / full_bytes,
                 "nodes": sum(len(s.nodes) for s in snapshots)}, checks)
    finally:
        await engine.close(owner, ref)


def verify(checks: list[tuple[Any, ...]]) -> None:
    from core.interaction.delta import apply_delta, make_delta
    from core.interaction.query import page_observation

    for kind, first, second, actual in checks:
        if kind == "page":
            if actual != page_observation(first, second):
                raise RuntimeError("Candidate query differs from authoritative Python")
        elif kind == "delta":
            if actual != make_delta(first, second) or (actual is not None and apply_delta(first, actual) != second):
                raise RuntimeError("Candidate delta differs from authoritative Python")


async def compact_acquisition(engine: Any, executable: Path, directory: Path, repetitions: int) -> list[dict[str, Any]]:
    """N04 isolated paired property-projection experiment; no mutation or capture changes."""
    from core.interaction.models import DesktopLaunch
    from tools.desktop.interaction_adapter import DesktopBinding, DesktopInteractionDriver

    title = "CP property profile " + uuid.uuid4().hex
    ref = await engine.open("qualification", DesktopLaunch(executable=str(executable), window_title=title,
                            argv=(title, str(directory / "compact-unused.txt")), timeout_sec=20))
    try:
        surface = engine._surfaces[ref.surface_id]
        if not isinstance(surface.binding, DesktopBinding) or not isinstance(surface.driver, DesktopInteractionDriver):
            raise RuntimeError("Exact owned native property profile required")
        binding, driver = surface.binding, surface.driver
        rows = []
        for i in range(repetitions + 3):
            values = {}
            elapsed = {}
            modes = ("full", "compact", "cache")
            order = modes[i % 3:] + modes[:i % 3]
            for mode in order:
                started = time.perf_counter_ns()
                values[mode] = await bounded(partial(driver._observe, binding.window, 5000,
                                                     semantic_only=mode != "full", cache_properties=mode == "cache"))
                elapsed[mode] = time.perf_counter_ns() - started
            if values["full"] != values["compact"] or values["full"] != values["cache"] or values["full"].truncated:
                raise RuntimeError("Compact or cached native property observation differs")
            rows.append({"pair": i, "warmup": i < 3, "order": order, "full_ns": elapsed["full"],
                         "compact_ns": elapsed["compact"], "cache_ns": elapsed["cache"],
                         "nodes": len(values["full"].nodes), "omitted_property_accessors_per_child": 4})
        return rows
    finally:
        await engine.close("qualification", ref)


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result = {}
    for mode in ("reference", "candidate"):
        metrics = {}
        for key in ("total_ms", "observe_ns", "candidate_or_reference_context_ns",
                    "peak_sampled_tree_rss_bytes", "sampled_tree_cpu_sec", "event_loop_lag_p95_ms"):
            values = sorted(float(row[mode][key]) for row in rows)
            metrics[key] = {"p50": statistics.median(values), "p95": values[math.ceil(.95 * len(values)) - 1],
                            "stdev": statistics.pstdev(values)}
        result[mode] = metrics
    return result


async def run(args: argparse.Namespace, directory: Path, executable: Path) -> dict[str, Any]:
    from core.interaction.native import native_engine
    from core.recovery import OPERATION_RECOVERY
    from scripts.interaction_backend_benchmark import loopback_server, measure
    from scripts.interaction_benchmark import Handler
    from scripts.interaction_native_candidate_profile import wheel_identity
    from tools.browser.manager import MANAGER

    wheel = wheel_identity()
    server = loopback_server() if args.workload == "browser" else None
    thread = threading.Thread(target=server.serve_forever, daemon=True) if server else None
    if thread is not None:
        thread.start()
    Handler.events.clear()
    url = f"http://127.0.0.1:{server.server_port}/" if server else ""
    rows = []
    acquisition = []
    OPERATION_RECOVERY.configure(directory / "recovery.jsonl", uuid.uuid4().hex)
    try:
        async with native_engine() as engine:
            if args.workload == "desktop":
                acquisition = await compact_acquisition(engine, executable, directory, args.repetitions)
            for i in range(args.repetitions + 3):
                order = ("reference", "candidate") if i % 2 == 0 else ("candidate", "reference")
                pair: dict[str, Any] = {"pair": i, "order": order, "warmup": i < 3}
                seed = f"cp-native-{i:03d}"
                append(directory / "pairs.jsonl", {"event": "pair_started", "pair": i, "order": order})
                for mode in order:
                    target_dir = directory / f"{i:03d}-{mode}"
                    target_dir.mkdir()
                    before = len(Handler.events)
                    checks: list[tuple[Any, ...]] = []

                    async def invoke(target_dir: Path = target_dir, mode: str = mode, seed: str = seed,
                                     checks: list[tuple[Any, ...]] = checks) -> dict[str, Any]:
                        metrics, collected = await exercise(engine, args, executable, url, seed, target_dir, mode)
                        checks.extend(collected)
                        return metrics

                    measured = await measure(invoke)
                    verify(checks)
                    if server and Handler.events[before:] != [seed.encode()]:
                        raise RuntimeError("Independent browser effect differs or duplicates")
                    if engine._surfaces or (await MANAGER.stats())["active_sessions"] != 0:
                        raise RuntimeError("Owned surface or session cleanup failed")
                    pair[mode] = {**measured, "parity": True, "independent_effect": True, "cleanup": True}
                    append(directory / "pairs.jsonl", {"event": "member_completed", "pair": i, "mode": mode, **pair[mode]})
                rows.append(pair)
    finally:
        OPERATION_RECOVERY.configure(None, None)
        if server is not None and thread is not None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Owned loopback server did not stop")
    if wheel_identity() != wheel:
        raise RuntimeError("Loaded native binary changed during live profiling")
    return {"wheel": wheel, "scope": "owned_fixture_read_only_context_candidates", "workload": args.workload,
            "candidate": args.candidate,
            "repetitions": args.repetitions, "samples": rows, "summary": summary(rows[3:]),
            "compact_acquisition": acquisition,
            "limitations": ["Small real fixtures; not real external app acceptance.",
                            "Legacy Rust backend is constant in both arms.",
                            "Context candidate never authorizes or replaces target resolution.",
                            "Property accessor counts are not measured COM RPC counts.",
                            "Process-tree metrics are sampled and may miss short-lived processes.",
                            "No automatic activation or safety verdict from this report."]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-native", action="store_true", required=True)
    parser.add_argument("--dedicated-windows-host", action="store_true")
    parser.add_argument("--workload", choices=("browser", "desktop"), required=True)
    parser.add_argument("--candidate", choices=("locator", "delta", "all-context"), default="all-context")
    parser.add_argument("--repetitions", type=int, choices=range(30, 101), default=30)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.workload == "desktop" and (os.name != "nt" or not args.dedicated_windows_host):
        raise RuntimeError("Desktop requires a dedicated authorized Windows host")
    directory = args.output.resolve()
    if directory.is_relative_to(ROOT) and not directory.is_relative_to(ROOT / "native/dist"):
        raise ValueError("Evidence must be outside source or under ignored native/dist")
    for key in list(os.environ):
        if key.startswith(("MCP_", "COMPUTERPILOT_")):
            del os.environ[key]
    os.environ.update(MCP_RUNTIME_STATE_DIR=str(directory / "state"), MCP_RUNTIME_MEMORY_DIR=str(directory / "memory"),
                      MCP_STATE_DIR=str(directory / "tunnel-state"), MCP_AUTHORITY_MODE="split",
                      MCP_EXTENSIONS_ENABLED="0", MCP_NATIVE_BACKEND="rust")
    from scripts.interaction_acceptance import fingerprint

    source = fingerprint()
    if not source["clean"]:
        raise RuntimeError("Live qualification requires exact clean source")
    directory.mkdir(parents=False, exist_ok=False)
    append(directory / "pairs.jsonl", {"event": "started", "source": source, "workload": args.workload})
    executable = directory / "fixture.exe"
    try:
        if args.workload == "desktop":
            compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                            f"/out:{executable}", str(ROOT / "tests/fixtures/interaction_winforms.cs")],
                           check=True, capture_output=True, timeout=30)
        report = asyncio.run(run(args, directory, executable))
        if fingerprint() != source:
            raise RuntimeError("Source changed during qualification")
        with (directory / "report.json").open("x", encoding="utf-8") as handle:
            json.dump({"source": source, "production_activation": False, **report}, handle, indent=2)
    except BaseException as exc:
        append(directory / "pairs.jsonl", {"event": "incomplete", "error_type": type(exc).__name__})
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
