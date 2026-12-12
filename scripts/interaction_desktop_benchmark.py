"""Cold paired desktop trial: clean legacy checkout vs development candidate.

Each path uses a fresh Python process and the same owned WinForms executable.
No personal files, existing windows, or clipboard contents are read. Counts of
Python backend/worker calls are not measured COM RPC counts.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any


def configure(root: Path, source: Path, backend: str) -> None:
    for key in list(os.environ):
        if key.startswith(("MCP_", "COMPUTERPILOT_")):
            del os.environ[key]
    os.environ.update(
        MCP_RUNTIME_STATE_DIR=str(root / "state"),
        MCP_RUNTIME_MEMORY_DIR=str(root / "memory"),
        MCP_AUTHORITY_MODE="split",
        MCP_EXTENSIONS_ENABLED="0",
        MCP_NATIVE_BACKEND=backend,
    )
    sys.path.insert(0, str(source))


def legacy(exe: Path, root: Path, title: str, seed: str) -> dict[str, Any]:
    from core.process_ownership import spawn_owned_process
    from core.recovery import OPERATION_RECOVERY
    from tools.desktop.uia import ElementLocator, NativeUIABackend, UIAutomationService, WindowLocator

    counters: dict[str, int] = {}

    class Measured(NativeUIABackend):
        def windows(self) -> list[Any]:
            counters["windows"] = counters.get("windows", 0) + 1
            return super().windows()

        def children(self, element: Any) -> list[Any]:
            counters["children"] = counters.get("children", 0) + 1
            return super().children(element)

        def properties(self, element: Any) -> dict[str, Any]:
            counters["properties"] = counters.get("properties", 0) + 1
            return super().properties(element)

        def runtime_id(self, element: Any) -> list[int]:
            counters["runtime_id"] = counters.get("runtime_id", 0) + 1
            return super().runtime_id(element)

    output = root / "effect.txt"
    OPERATION_RECOVERY.configure(root / "recovery.jsonl", uuid.uuid4().hex)
    service = UIAutomationService(Measured())
    start = time.perf_counter()
    child = spawn_owned_process(
        [str(exe), title, str(output)],
        cwd=root,
        env=dict(os.environ),
        creationflags=0,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        require_native=True,
    )
    pid = child.pid
    try:
        window = WindowLocator(pid=pid, title=title)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert child.poll() is None
            if service.list_windows(window, limit=1)["total_count"] == 1:
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("Legacy owned fixture not discovered")
        snapshot = service.find_elements(window, ElementLocator(), limit=100)
        observed = time.perf_counter()
        service.set_value(window, ElementLocator(name="Fixture input"), seed)
        service.invoke(window, ElementLocator(name="Apply fixture", control_type="ButtonControl"))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if output.exists() and output.read_text(encoding="utf-8-sig") == seed:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Independent legacy effect not observed")
        acted = time.perf_counter()
        result = {
            "open_observe_ms": (observed - start) * 1000,
            "act_verify_ms": (acted - observed) * 1000,
            "snapshot_bytes": len(json.dumps(snapshot, ensure_ascii=False).encode()),
            "nodes": snapshot["count"],
            "uia_backend_method_calls": counters,
        }
    finally:
        child.close_ownership()
        OPERATION_RECOVERY.configure(None, None)
    assert child.poll() is not None
    return {
        **result,
        "effect_verified": True,
        "owned_process_exited": True,
        "effect_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }


async def unified(exe: Path, root: Path, title: str, seed: str) -> dict[str, Any]:
    from core.errors import ToolError, valid_native_uia_diagnostic
    from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
    from core.interaction.models import DesktopLaunch, Locator
    from core.interaction.native import native_engine
    from core.recovery import OPERATION_RECOVERY
    from tools.desktop import interaction_worker
    from tools.desktop.interaction_adapter import DesktopBinding

    calls: list[dict[str, Any]] = []
    original = interaction_worker.call_worker

    def measured(call: Any, **kw: Any) -> Any:
        start = time.perf_counter()
        monotonic_start = time.monotonic()
        code = None
        diagnostic = None
        try:
            return original(call, **kw)
        except ToolError as exc:
            code = exc.code if exc.code.isascii() and exc.code.replace("_", "").isalnum() and len(exc.code) <= 100 else "unclassified"
            diagnostic = exc.hint if valid_native_uia_diagnostic(exc.hint) else None
            raise
        finally:
            # Both clocks and the actual remaining worker budget are useful on
            # Windows VMs; do not infer admission latency from worker time alone.
            budget = kw.get("timeout_sec")
            approved = getattr(getattr(call, "request", None), "timeout_sec", None)
            calls.append({"kind": call.kind, "wall_ms": (time.perf_counter() - start) * 1000,
                          "monotonic_ms": (time.monotonic() - monotonic_start) * 1000,
                          "worker_budget_ms": budget * 1000 if budget is not None else None,
                          "approved_action_ms": approved * 1000 if approved is not None else None,
                          "error": code, "diagnostic": diagnostic})

    interaction_worker.call_worker = measured
    output = root / "effect.txt"

    def report_failure(request: ActionRequest, receipt: ActionReceipt) -> None:
        if receipt.outcome == "verified":
            return
        durable = None
        try:
            replay = OPERATION_RECOVERY.interaction_replay(
                "benchmark", request.request_id, request.model_dump_json().encode(),
            )
            if replay is not None:
                durable = {k: replay.get(k) for k in ("state", "dispatch_stage", "known_result", "uncertain_reason")}
        except ToolError:
            durable = {"state": "unavailable"}
        # Bounded synthetic fixture evidence only. Do not retry an uncertain
        # operation or emit request values, raw journal records or credentials.
        print("CP_DESKTOP_FAILURE=" + json.dumps({
            "verb": request.verb, "receipt": receipt.outcome, "retry_allowed": receipt.retry_allowed,
            "durable": durable, "calls": calls, "effect_exists": output.is_file(),
        }), flush=True)

    OPERATION_RECOVERY.configure(root / "recovery.jsonl", uuid.uuid4().hex)
    try:
        async with native_engine() as engine:
            start = time.perf_counter()
            ref = await engine.open(
                "benchmark", DesktopLaunch(executable=str(exe), argv=(title, str(output)), window_title=title, timeout_sec=20)
            )
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, DesktopBinding) and binding.owned is not None
            snapshot = await engine.observe("benchmark", ref)
            observed = time.perf_counter()
            assert not snapshot.truncated
            input_loc = Locator(role="textbox", name="Fixture input")
            target = await engine.find("benchmark", ref, snapshot.snapshot_id, input_loc)
            request = ActionRequest(
                request_id=uuid.uuid4().hex,
                target=target,
                verb="fill",
                value=seed,
                expected=Expectation(locator=input_loc, property="value", equals=seed),
                timeout_sec=15,
            )
            await engine.approve("benchmark", request)
            first = await engine.act("benchmark", request)
            report_failure(request, first)
            assert first.outcome == "verified", first
            snapshot2 = await engine.observe("benchmark", ref)
            target = await engine.find("benchmark", ref, snapshot2.snapshot_id, Locator(role="button", name="Apply fixture"))
            request = ActionRequest(
                request_id=uuid.uuid4().hex,
                target=target,
                verb="click",
                expected=Expectation(locator=Locator(role="text", name="Applied: " + seed), property="name", equals="Applied: " + seed),
                timeout_sec=15,
            )
            await engine.approve("benchmark", request)
            second = await engine.act("benchmark", request)
            report_failure(request, second)
            assert second.outcome == "verified", second
            assert output.read_text(encoding="utf-8-sig") == seed
            acted = time.perf_counter()
            await engine.close("benchmark", ref)
            assert binding.owned.poll() is not None
            return {
                "open_observe_ms": (observed - start) * 1000,
                "act_verify_ms": (acted - observed) * 1000,
                "snapshot_bytes": len(snapshot.model_dump_json().encode()) + len(snapshot2.model_dump_json().encode()),
                "nodes": len(snapshot.nodes) + len(snapshot2.nodes),
                "worker_calls": calls,
                "effect_verified": True,
                "owned_process_exited": True,
                "effect_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            }
    finally:
        interaction_worker.call_worker = original
        OPERATION_RECOVERY.configure(None, None)


def child_main(args: argparse.Namespace) -> int:
    configure(args.root, args.source, args.backend)
    title = "CP desktop benchmark " + uuid.uuid4().hex
    start = time.perf_counter()
    row = (
        legacy(args.fixture, args.root, title, args.seed)
        if args.child == "legacy"
        else asyncio.run(unified(args.fixture, args.root, title, args.seed))
    )
    row["task_total_ms"] = (time.perf_counter() - start) * 1000
    print("CP_BENCHMARK=" + json.dumps(row), flush=True)
    return 0


def parent(args: argparse.Namespace) -> int:
    import math
    import statistics
    import tempfile

    sys.path.insert(0, str(args.source))
    from scripts.interaction_acceptance import fingerprint
    from scripts.interaction_benchmark import Resources

    baseline = args.baseline.resolve(strict=True)
    source = args.source.resolve(strict=True)
    baseline_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=baseline, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=baseline).strip():
        raise RuntimeError("Legacy comparison checkout is dirty")
    identity = fingerprint()
    rows: dict[str, list[dict[str, Any]]] = {"legacy": [], "unified": []}
    with tempfile.TemporaryDirectory(prefix="cp-desktop-bench-") as raw:
        root = Path(raw)
        exe = root / "fixture.exe"
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/target:winexe",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                f"/out:{exe}",
                str(source / "tests/fixtures/interaction_winforms.cs"),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        for i in range(args.repetitions):
            seed = f"fixture-{i:03d}"
            for name in ("legacy", "unified") if i % 2 == 0 else ("unified", "legacy"):
                trial = root / f"{i}-{name}"
                trial.mkdir()
                checkout = baseline if name == "legacy" else source
                cmd = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--child",
                    name,
                    "--root",
                    str(trial),
                    "--source",
                    str(checkout),
                    "--fixture",
                    str(exe),
                    "--seed",
                    seed,
                    "--backend",
                    args.backend,
                ]
                start = time.perf_counter()
                with Resources() as resource:
                    result = subprocess.run(cmd, cwd=checkout, capture_output=True, text=True, timeout=75)
                if result.returncode:
                    raise RuntimeError(f"{name} trial failed: {result.stderr[-3000:]} {result.stdout[-3000:]}")
                line = next(line for line in result.stdout.splitlines() if line.startswith("CP_BENCHMARK="))
                row = json.loads(line.removeprefix("CP_BENCHMARK="))
                rows[name].append(
                    {"pair": i, "cold_process": True, "process_total_ms": (time.perf_counter() - start) * 1000, **row, **resource.report()}
                )
                print(name, i, row["task_total_ms"], flush=True)
            assert rows["legacy"][-1]["effect_sha256"] == rows["unified"][-1]["effect_sha256"]
    assert fingerprint() == identity

    def summary(data: list[dict[str, Any]]) -> dict[str, Any]:
        result = {}
        for key in (
            "open_observe_ms",
            "act_verify_ms",
            "task_total_ms",
            "process_total_ms",
            "snapshot_bytes",
            "peak_sampled_tree_rss_bytes",
            "sampled_tree_cpu_sec",
        ):
            values = sorted(x[key] for x in data)
            result[key] = {"p50": statistics.median(values), "p95": values[math.ceil(0.95 * len(values)) - 1]}
        return result

    report = {
        "scope": "cold_desktop_clean_legacy_vs_dirty_candidate",
        "legacy_sha": baseline_sha,
        "candidate": identity,
        "backend_requested": args.backend,
        "repetitions": args.repetitions,
        "samples": rows,
        "summary": {name: summary(group) for name, group in rows.items()},
        "limitations": [
            "Small cold sample; not a full release benchmark.",
            "Sampled process-tree CPU/RSS can miss short-lived processes.",
            "Worker calls and legacy Python backend methods are not direct COM RPC counts.",
            "Unified path adds durable exact identity, admission, repeated observations and verification.",
            "No foreground input, warm soak, DPI matrix, model or FFI measurements.",
        ],
    }
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
    print(json.dumps(report["summary"]), flush=True)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", choices=("legacy", "unified"))
    parser.add_argument("--root", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--seed")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--backend", choices=("python", "rust"), default="python")
    parser.add_argument("--repetitions", type=int, choices=range(1, 31), default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raise SystemExit(child_main(args) if args.child else parent(args))
