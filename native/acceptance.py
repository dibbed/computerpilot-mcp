"""Measure the actual SDK write and extension framing paths in isolated source copies."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from zipfile import ZipFile


def latency_summary(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "p50_ms": statistics.median(ordered),
        "p95_ms": ordered[math.ceil(len(ordered) * 0.95) - 1],
        "p99_ms": ordered[math.ceil(len(ordered) * 0.99) - 1],
        "mean_ms": statistics.fmean(ordered),
        "reciprocal_mean_ops_per_sec": 1000 * len(ordered) / sum(ordered),
    }


async def measure(
    invoke: Callable[[], Awaitable[Any]],
    validate: Callable[[Any], str],
    runs: int,
) -> dict[str, Any]:
    import psutil

    from scripts.perf_benchmark import PeakRSSSampler

    for _ in range(5):
        validate(await invoke())
    sampler = PeakRSSSampler()
    try:
        psutil.Process().io_counters()
        io_available = True
    except (AttributeError, psutil.Error):
        io_available = False
    samples: list[float] = []
    cpu_samples: list[float] = []
    digest = ""
    sampler.start()
    try:
        for _ in range(runs):
            started_cpu = time.process_time_ns()
            started = time.perf_counter_ns()
            result = await invoke()
            samples.append((time.perf_counter_ns() - started) / 1_000_000)
            cpu_samples.append((time.process_time_ns() - started_cpu) / 1_000_000)
            digest = validate(result)
    finally:
        resources = sampler.stop()
    return {
        **latency_summary(samples),
        "samples_ms": samples,
        "cpu_samples_ms": cpu_samples,
        "cpu_scope": "current process, including benchmark sampler",
        "peak_process_tree_rss_bytes": resources.peak_rss_bytes,
        "sampled_process_tree_read_bytes": resources.read_bytes if io_available else None,
        "sampled_process_tree_write_bytes": resources.write_bytes if io_available else None,
        "resource_scope": "whole measurement including verification; sampled OS counters, not physical disk traffic",
        "output_sha256": digest,
        "warmups": 5,
        "runs": runs,
        "p99_exploratory": runs < 100,
    }


async def worker(backend: str, runs: int) -> dict[str, Any]:
    from mcp import Client

    from core.extensions.transport import BoundedByteFrameReader, parse_session_message
    from core.native_acceleration import native_kernels
    from core.registry import create_server

    assert "computerpilot_native" not in sys.modules
    started = time.perf_counter_ns()
    server = create_server()
    async with Client(server, raise_exceptions=True) as client:
        catalog = await client.list_tools()
        health = await client.call_tool("server_health", {})
        assert not health.is_error and isinstance(health.structured_content, dict)
        assert health.structured_content["ok"] is True
        mode = "auto" if backend == "default" else backend
        assert health.structured_content["native_backend"] == {
            "mode": mode, "state": "disabled" if mode == "python" else "not_initialized",
            "selected": "python" if mode == "python" else None,
        }
        startup_ms = (time.perf_counter_ns() - started) / 1_000_000
        assert "computerpilot_native" not in sys.modules, "Discovery or health imported the native extension"
        started = time.perf_counter_ns()
        kernels = native_kernels()
        assert (kernels is not None) == (backend != "python")
        first_use_ms = (time.perf_counter_ns() - started) / 1_000_000
        active_health = await client.call_tool("server_health", {})
        assert not active_health.is_error and isinstance(active_health.structured_content, dict)
        assert active_health.structured_content["native_backend"] == {
            "mode": mode, "state": "disabled" if mode == "python" else "active",
            "selected": "python" if mode == "python" else "rust",
        }
        cases: dict[str, Any] = {}

        for name, payload in (("small", "hello"), ("large_unicode", "فارسی🌱" * 70_000)):
            line = json.dumps(
                {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": payload}]}},
                ensure_ascii=False, separators=(",", ":"),
            )
            raw = (line + "\n").encode("utf-8")

            async def frame_once(raw: bytes = raw) -> list[str]:
                reader = BoundedByteFrameReader()
                frames: list[str] = []
                for offset in range(0, len(raw), 65_536):
                    frames.extend(reader.feed_chunk(raw[offset:offset + 65_536]))
                for frame in frames:
                    parsed = parse_session_message(frame)
                    assert not isinstance(parsed, Exception), parsed
                assert reader.buffer_size == 0
                return frames

            def verify_frame(frames: list[str], expected: str = line) -> str:
                assert frames == [expected]
                return hashlib.sha256(frames[0].encode("utf-8")).hexdigest()

            cases["frame_" + name] = await measure(frame_once, verify_frame, runs)

        with tempfile.TemporaryDirectory(prefix="cp-native-write-") as directory:
            target = Path(directory) / "sample.txt"
            before = "a" * 1_000_000
            after = before[:500_000] + "b" + before[500_001:]
            target.write_bytes(before.encode("utf-8"))
            expected = before

            async def write_once() -> Any:
                nonlocal expected
                expected = after if expected == before else before
                return await client.call_tool(
                    "write_file",
                    {"path": str(target), "content": expected, "encoding": "utf-8",
                     "backup": False, "validate_python": False},
                )

            def verify_write(result: Any) -> str:
                assert not result.is_error
                assert result.structured_content["ok"] is True
                assert result.structured_content["bytes_changed"] == 1
                content = target.read_bytes()
                assert content == expected.encode("utf-8")
                return hashlib.sha256(content).hexdigest()

            cases["sdk_write_1mb"] = await measure(write_once, verify_write, runs)

    return {
        "backend": backend,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "sdk_startup_catalog_health_ms": startup_ms,
        "backend_first_use_ms": first_use_ms,
        "catalog_count": len(catalog.tools),
        "discovery_native_import": False,
        "cases": cases,
    }


def compare(runs: int) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("MCP_", "PYTHON"))
           and key.upper() != "COMPUTERPILOT_INTERNAL_RESOURCE_CAPABILITY"}
    env["MCP_EXTENSIONS_ENABLED"] = "0"
    reports: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="cp-native-acceptance-") as directory:
        temporary = Path(directory)
        archive = temporary / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), commit], cwd=root, check=True, timeout=60)
        for backend in ("python", "rust", "default"):
            source = temporary / backend
            source.mkdir()
            with ZipFile(archive) as snapshot:
                snapshot.extractall(source)
            if backend == "default":
                env.pop("MCP_NATIVE_BACKEND", None)
            else:
                env["MCP_NATIVE_BACKEND"] = backend
            output = temporary / (backend + ".json")
            started = time.perf_counter_ns()
            subprocess.run([sys.executable, "main.py", "--check"], cwd=source, env=env, check=True, timeout=60)
            cold_check_ms = (time.perf_counter_ns() - started) / 1_000_000
            subprocess.run(
                [sys.executable, "-m", "native.acceptance", "--worker", "--backend", backend,
                 "--runs", str(runs), "--output", str(output)],
                cwd=source, env=env, check=True, timeout=240,
            )
            reports[backend] = json.loads(output.read_text(encoding="utf-8"))
            reports[backend]["cold_check_process_ms"] = cold_check_ms
    python_report = reports["python"]
    for backend in ("rust", "default"):
        report = reports[backend]
        assert python_report["catalog_count"] == report["catalog_count"]
        assert python_report["cases"].keys() == report["cases"].keys()
        for name, case in python_report["cases"].items():
            assert case["output_sha256"] == report["cases"][name]["output_sha256"], (backend, name)
    return {
        "source_commit": commit,
        "scope": "same-host fresh-process Python, Rust and default; in-memory SDK write and extension frame+SDK parse; no live tunnel",
        "output_parity": True,
        "reports": reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--backend", choices=("python", "rust", "default"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.runs <= 100:
        parser.error("runs must be 1..100")
    if args.worker:
        root = Path(__file__).resolve().parents[1]
        expected_mode = None if args.backend == "default" else args.backend
        if (root / ".git").exists() or args.backend is None or expected_mode != os.getenv("MCP_NATIVE_BACKEND"):
            parser.error("worker requires an isolated source export and matching backend")
        result = asyncio.run(worker(args.backend, args.runs))
    else:
        result = compare(args.runs)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
