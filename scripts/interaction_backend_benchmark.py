"""Paired real interaction workloads on one immutable source, with explicit backends.

Runs only synthetic owned fixtures. A fresh worker per measured pair member
separates backend selection and state. First and second invocations are retained
separately. No formal acceptance or individual kernel speedup is inferred.
"""
from __future__ import annotations

import argparse
import asyncio
import errno
import hashlib
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from random import SystemRandom
from typing import IO, Any

ROOT = Path(__file__).resolve().parents[1]
MODES = ("python", "rust")


def pair_order(index: int) -> tuple[str, str]:
    return MODES if index % 2 == 0 else ("rust", "python")


def validate_member(row: dict[str, Any], mode: str, seed: str) -> None:
    if row["backend"] != {"mode": mode, "state": "disabled" if mode == "python" else "active", "selected": mode}:
        raise ValueError("Explicit backend did not match the observed selection")
    if row["seed"] != seed or len(row["invocations"]) != 2:
        raise ValueError("Paired workload identity differs")
    for item in row["invocations"]:
        if item["effect_verified"] is not True or item["cleanup"] is not True or item["effect_value"] != seed:
            raise ValueError("Independent effect or owned cleanup is not verified")
        for key in ("total_ms", "open_observe_ms", "act_verify_ms", "snapshot_bytes", "peak_sampled_tree_rss_bytes",
                    "sampled_tree_cpu_sec", "event_loop_lag_p95_ms"):
            value = item[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("Invalid benchmark measurement")


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        raise ValueError("No complete pairs")
    output: dict[str, Any] = {}
    for mode in MODES:
        output[mode] = {}
        for index, name in enumerate(("first", "second")):
            group = [row[mode]["invocations"][index] for row in rows]
            metrics = {}
            for key in ("total_ms", "open_observe_ms", "act_verify_ms", "snapshot_bytes", "peak_sampled_tree_rss_bytes",
                        "sampled_tree_cpu_sec", "event_loop_lag_p95_ms"):
                values = sorted(item[key] for item in group)
                metrics[key] = {"p50": statistics.median(values), "p95": values[math.ceil(len(values) * .95) - 1],
                                "stdev": statistics.pstdev(values)}
            output[mode][name] = metrics
    return output


def loopback_server() -> ThreadingHTTPServer:
    from scripts.interaction_benchmark import Handler

    rng = SystemRandom()
    for _ in range(64):
        try:
            return ThreadingHTTPServer(("127.0.0.1", rng.randint(49152, 65534)), Handler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(exc, "winerror", None) not in (10013, 10048):
                raise
    raise RuntimeError("Cannot reserve a Chromium-compatible fixture port")


async def measure(invoke: Any) -> dict[str, Any]:
    from scripts.interaction_benchmark import Resources

    lag: list[float] = []
    stop = asyncio.Event()

    async def sample() -> None:
        while not stop.is_set():
            expected = time.perf_counter() + .01
            await asyncio.sleep(.01)
            lag.append(max(0.0, time.perf_counter() - expected) * 1000)

    monitor = asyncio.create_task(sample())
    start = time.perf_counter()
    try:
        with Resources() as resources:
            row = await invoke()
        elapsed = (time.perf_counter() - start) * 1000
    finally:
        stop.set()
        await monitor
    if not lag:
        raise RuntimeError("Event loop sampler did not run")
    return {**row, **resources.report(), "total_ms": elapsed,
            "event_loop_lag_p95_ms": sorted(lag)[math.ceil(len(lag) * .95) - 1], "event_loop_lag_samples": len(lag)}


async def browser(root: Path, seed: str) -> list[dict[str, Any]]:
    from core.interaction.native import native_engine
    from core.recovery import OPERATION_RECOVERY
    from scripts.interaction_benchmark import Handler, unified
    from tools.browser.manager import MANAGER

    Handler.events.clear()
    server = loopback_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(root / "recovery.jsonl", uuid.uuid4().hex)
    rows = []
    try:
        async with native_engine() as engine:
            url = f"http://127.0.0.1:{server.server_port}/"
            for index in range(2):
                async def invoke() -> dict[str, Any]:
                    return await unified(engine, url, seed)

                row = await measure(invoke)
                assert Handler.events == [seed.encode()] * (index + 1)
                assert (await MANAGER.stats())["active_sessions"] == 0
                rows.append({**row, "effect_verified": True, "cleanup": True, "effect_value": seed})
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("Loopback fixture did not stop")
    return rows


async def desktop(root: Path, seed: str, fixture: Path) -> list[dict[str, Any]]:
    from scripts.interaction_desktop_benchmark import unified

    rows = []
    for index in range(2):
        target = root / str(index)
        target.mkdir()
        title = "CP paired benchmark " + uuid.uuid4().hex

        async def invoke(target: Path = target, title: str = title) -> dict[str, Any]:
            return await unified(fixture, target, title, seed)

        row = await measure(invoke)
        assert row["effect_verified"] is True and row["owned_process_exited"] is True
        actual = (target / "effect.txt").read_text(encoding="utf-8-sig")
        assert actual == seed
        rows.append({**row, "cleanup": True, "effect_value": actual})
    return rows


def worker(args: argparse.Namespace) -> None:
    root = Path(tempfile.mkdtemp(prefix="cp-backend-pair-")).resolve()
    verified = False
    try:
        for key in list(os.environ):
            if key.startswith(("MCP_", "COMPUTERPILOT_")):
                del os.environ[key]
        os.environ.update(MCP_RUNTIME_STATE_DIR=str(root / "state"), MCP_RUNTIME_MEMORY_DIR=str(root / "memory"),
                          MCP_STATE_DIR=str(root / "tunnel-state"), MCP_AUTHORITY_MODE="split",
                          MCP_EXTENSIONS_ENABLED="0", MCP_NATIVE_BACKEND=args.backend)
        from core.native_acceleration import native_backend_status, native_kernels

        start = time.perf_counter_ns()
        kernels = native_kernels()
        load_ns = time.perf_counter_ns() - start
        assert (kernels is not None) == (args.backend == "rust")
        rows = asyncio.run(browser(root, args.seed) if args.workload == "browser" else desktop(root, args.seed, args.fixture))
        result = {"backend": native_backend_status(), "seed": args.seed, "backend_first_use_ns": load_ns, "invocations": rows}
        validate_member(result, args.backend, args.seed)
        verified = True
        print("CP_PAIR=" + json.dumps(result), flush=True)
    finally:
        if verified:
            if root.parent != Path(tempfile.gettempdir()).resolve():
                raise RuntimeError("Owned benchmark directory escaped temporary storage")
            shutil.rmtree(root)
        else:
            print("Unverified fixture retained locally: " + str(root), file=sys.stderr, flush=True)


def _echo_roundtrip(writer: IO[bytes], reader: IO[bytes]) -> float:
    payload = b"x" * 4096
    if reader.read(1) != b"R":
        raise RuntimeError("Owned pipe probe did not become ready")
    start = time.perf_counter_ns()
    writer.write(payload)
    writer.flush()
    reply = reader.read(len(payload))
    elapsed = time.perf_counter_ns() - start
    if reply != payload:
        raise RuntimeError("Incomplete pipe echo")
    return elapsed / 1e6


def desktop_transport(repetitions: int, env: dict[str, str]) -> list[dict[str, Any]]:
    """Measure owned creation and a ready Python pipe echo outside timed UIA pairs."""
    from core.process_ownership import spawn_owned_process

    code = ("import sys; out=sys.stdout.buffer; out.write(b'R'); out.flush(); "
            "out.write(sys.stdin.buffer.read(4096)); out.flush()")
    samples = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        for index in range(repetitions + 1):
            start = time.perf_counter_ns()
            proc = spawn_owned_process(
                [sys.executable, "-E", "-s", "-c", code], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000, require_native=True,
            )
            try:
                spawn_ms = (time.perf_counter_ns() - start) / 1e6
                if proc.stdin is None or proc.stdout is None:
                    raise RuntimeError("Missing owned process pipes")
                echo_ms = pool.submit(_echo_roundtrip, proc.stdin, proc.stdout).result(timeout=10)
                if proc.wait(timeout=5) != 0:
                    raise RuntimeError("Owned pipe probe failed")
            finally:
                proc.close_ownership()
                for stream in (proc.stdin, proc.stdout):
                    if stream is not None:
                        stream.close()
            samples.append({"warmup": index == 0, "spawn_owned_ms": spawn_ms, "echo_4096_ms": echo_ms})
    return samples


def parent(args: argparse.Namespace) -> None:
    from scripts.interaction_acceptance import fingerprint

    identity = fingerprint()
    if not identity["clean"]:
        raise RuntimeError("Paired benchmark requires a clean source")
    if args.workload == "desktop" and os.name != "nt":
        raise RuntimeError("Desktop workload requires Windows")
    directory = args.output.resolve()
    directory.mkdir(parents=False, exist_ok=False)
    fixture = directory / "fixture.exe"
    if args.workload == "desktop":
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                        f"/out:{fixture}", str(ROOT / "tests/fixtures/interaction_winforms.cs")],
                       check=True, capture_output=True, timeout=30)
    pairs = []
    env = {key: value for key, value in os.environ.items() if not key.startswith(("MCP_", "COMPUTERPILOT_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with (directory / "pairs.jsonl").open("x", encoding="utf-8") as log:
        for index in range(args.repetitions + 1):
            seed = f"cp-pair-{index:03d}"
            pair: dict[str, Any] = {"index": index, "order": pair_order(index), "warmup_pair": index == 0}
            for mode in pair_order(index):
                command = [sys.executable, "-B", "-m", "scripts.interaction_backend_benchmark", "--worker",
                           "--workload", args.workload, "--backend", mode, "--seed", seed, "--fixture", str(fixture)]
                start = time.perf_counter()
                completed = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
                if completed.returncode:
                    # Keep diagnostics locally. These are development artifacts,
                    # not a reason to retry an uncertain fixture effect.
                    with (directory / "failure.json").open("x", encoding="utf-8") as failure:
                        json.dump({"pair": index, "backend": mode, "workload": args.workload,
                                   "exit_code": completed.returncode, "partial_pair": pair,
                                   "stdout_tail": completed.stdout[-12000:], "stderr_tail": completed.stderr[-12000:]},
                                  failure, indent=2)
                    raise RuntimeError(f"Paired worker failed: {mode}, pair {index}; inspect local failure.json")
                line = next(line for line in completed.stdout.splitlines() if line.startswith("CP_PAIR="))
                row = json.loads(line.removeprefix("CP_PAIR="))
                validate_member(row, mode, seed)
                row["process_total_ms"] = (time.perf_counter() - start) * 1000
                pair[mode] = row
            log.write(json.dumps(pair) + "\n")
            log.flush()
            os.fsync(log.fileno())
            pairs.append(pair)
            print(f"PAIR {index}/{args.repetitions} verified", flush=True)
    transport = desktop_transport(args.repetitions, env) if args.workload == "desktop" else []
    after = fingerprint()
    if after != identity:
        raise RuntimeError("Source changed during paired benchmark")
    result = {"source": identity, "source_stable": True, "workload": args.workload, "pairs": args.repetitions,
              "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest() if fixture.is_file() else None,
              "scope": "same_source_actual_owned_interaction_python_vs_existing_rust_backend",
              "summary": summary(pairs[1:]), "samples": pairs, "transport": transport,
              "limitations": ["First pair discarded as warmup; first/second invocations within fresh workers kept separate.",
                              "Desktop application and isolated UIA worker reopen each invocation; not warm COM acquisition.",
                              "Transport measures native owned spawn and a ready 4 KiB Python pipe echo separately from UIA.",
                              "Sampled CPU/RSS can miss short-lived processes; loop lag is sampled, not OS wait attribution.",
                              "No direct COM RPC/FFI cost, physical input, model or per-kernel attribution. Not formal acceptance."]}
    with (directory / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["summary"]), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", choices=("browser", "desktop"), required=True)
    parser.add_argument("--repetitions", type=int, choices=range(1, 101), default=30)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--execute-native", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--backend", choices=MODES, help=argparse.SUPPRESS)
    parser.add_argument("--seed", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        if not args.backend or not args.seed or (args.workload == "desktop" and not args.fixture):
            parser.error("Incomplete internal worker arguments")
        worker(args)
    else:
        if not args.execute_native or args.output is None:
            parser.error("Explicit --execute-native and new --output directory required")
        parent(args)


if __name__ == "__main__":
    main()
