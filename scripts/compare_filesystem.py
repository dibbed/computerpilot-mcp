"""Compare exact text reads across local MCP servers over the same stdio client.

Install a pinned filesystem server in a disposable npm prefix separately. This
script never installs packages, executes arbitrary tool arguments, or touches
operator files. Both servers read only generated fixtures.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import psutil
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def quantiles(samples: list[float]) -> dict[str, float]:
    if not samples:
        raise ValueError("No samples")
    ordered = sorted(samples)
    return {
        "median_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 3),
    }


def verify_text(response: Any, expected: str) -> None:
    if response.is_error:
        raise RuntimeError("Read tool reported an error")
    payload = response.structured_content
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError("Read tool returned failure")
    if isinstance(payload, dict) and isinstance(payload.get("content"), str):
        actual = payload["content"]
    else:
        blocks = response.content
        if len(blocks) != 1 or getattr(blocks[0], "type", None) != "text":
            raise RuntimeError("Unexpected text read response")
        actual = blocks[0].text
    if actual != expected:
        raise RuntimeError("Read workload returned different content")


async def workload(client: Client, tool: str, paths: list[Path], expected: str, concurrency: int) -> dict[str, Any]:
    async def read(path: Path) -> float:
        started = time.perf_counter()
        response = await client.call_tool(tool, {"path": str(path)})
        elapsed = (time.perf_counter() - started) * 1000
        verify_text(response, expected)
        return elapsed

    started = time.perf_counter()
    samples: list[float] = []
    for offset in range(0, len(paths), concurrency):
        samples.extend(await asyncio.gather(*(read(path) for path in paths[offset:offset + concurrency])))
    elapsed = time.perf_counter() - started
    return {
        "concurrency": concurrency, "calls": len(samples),
        **quantiles(samples), "wall_ms": round(elapsed * 1000, 3),
        "reads_per_second": round(len(samples) / elapsed, 3),
        "samples_ms": [round(x, 3) for x in samples],
    }


async def one_session(
    parameters: StdioServerParameters, tool: str, paths: list[Path], expected: str,
) -> dict[str, Any]:
    peak_rss = 0
    process = psutil.Process()

    async def sample_tree() -> None:
        nonlocal peak_rss
        while True:
            total = 0
            for child in process.children(recursive=True):
                try:
                    total += child.memory_info().rss
                except psutil.Error:
                    pass
            peak_rss = max(peak_rss, total)
            await asyncio.sleep(0.025)

    sampler = asyncio.create_task(sample_tree())
    try:
        started = time.perf_counter()
        async with Client(stdio_client(parameters), read_timeout_seconds=20) as client:
            listing = await client.list_tools()
            startup = (time.perf_counter() - started) * 1000
            if tool not in {item.name for item in listing.tools}:
                raise RuntimeError(f"Missing equivalent tool: {tool}")
            for path in paths[:5]:
                verify_text(await client.call_tool(tool, {"path": str(path)}), expected)
            cases = [await workload(client, tool, paths, expected, n) for n in (1, 4, 8)]
        return {
            "startup_to_catalog_ms": round(startup, 3), "tool_count": len(listing.tools),
            "peak_sampled_child_tree_rss_bytes": peak_rss, "workloads": cases,
        }
    finally:
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)


async def compare(entry: Path, runs: int) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node is not available")
    package = json.loads((entry.parent.parent / "package.json").read_text(encoding="utf-8"))
    if package.get("name") != "@modelcontextprotocol/server-filesystem":
        raise ValueError("Expected the official filesystem package entry point")
    if not entry.is_file():
        raise ValueError("Filesystem server entry point does not exist")
    content = "0123456789abcdef" * 64
    report: dict[str, Any] = {
        "transport": "stdio", "platform": platform.platform(), "python": platform.python_version(),
        "node": subprocess.check_output([node, "--version"], text=True, timeout=10).strip(),
        "filesystem_version": package["version"], "fixture_bytes": len(content.encode()),
        "fixture_sha256": hashlib.sha256(content.encode()).hexdigest(), "warmups_per_session": 5,
        "rss_scope": "sampled sum of child-process RSS; excludes benchmark client; not peak working-set proof",
        "scope": "exact text reads only; not security, feature, or general performance equivalence",
        "runs": [],
    }
    with tempfile.TemporaryDirectory(prefix="mcp-comparison-") as directory:
        root = Path(directory)
        fixtures = root / "files"
        fixtures.mkdir()
        paths = [fixtures / f"fixture-{i:02d}.txt" for i in range(32)]
        for path in paths:
            path.write_text(content, encoding="utf-8")
        for run in range(runs):
            state = root / f"state-{run}"
            env = {
                "MCP_RUNTIME_STATE_DIR": str(state), "MCP_RUNTIME_MEMORY_DIR": str(state / "memory"),
                "MCP_TOOL_PROFILE": "full", "MCP_NATIVE_READ_BATCH_ENABLED": "0",
                "MCP_EXTENSIONS_ENABLED": "0", "MCP_LSP_PERSISTENT_ENABLED": "0",
            }
            pilot = StdioServerParameters(command=sys.executable, args=[str(ROOT / "main.py")], cwd=ROOT, env=env)
            filesystem = StdioServerParameters(command=node, args=[str(entry), str(fixtures)], cwd=fixtures)
            pair: dict[str, Any] = {}
            order = [("computerpilot", pilot, "read_file"), ("filesystem", filesystem, "read_text_file")]
            if run % 2:
                order.reverse()
            for name, params, tool in order:
                pair[name] = await asyncio.wait_for(one_session(params, tool, paths, content), timeout=120)
            report["runs"].append(pair)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filesystem-entry", required=True, type=Path)
    parser.add_argument("--runs", default=3, type=int, choices=range(1, 11))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = asyncio.run(compare(args.filesystem_entry.resolve(), args.runs))
    for name in ("rev-parse", "status"):
        command = ["git", name, "HEAD"] if name == "rev-parse" else ["git", name, "--porcelain", "--untracked-files=normal"]
        try:
            result = subprocess.check_output(command, cwd=ROOT, text=True, timeout=10).strip()
            report["source_commit" if name == "rev-parse" else "source_dirty"] = result if name == "rev-parse" else bool(result)
        except (OSError, subprocess.SubprocessError):
            report["source_commit" if name == "rev-parse" else "source_dirty"] = None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print("comparison_report=" + str(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
