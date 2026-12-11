"""Single controlled ARM64 reproduction on an immutable diagnostic checkout.

This is not a release gate or an acceptance retry. Only fixed synthetic tests
and bounded timing metadata are collected; neither source nor deadlines change.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

TESTS = (
    "tests/test_terminal_platform.py::test_direct_terminal_can_run_alongside_independent_job[run_powershell]",
    "tests/test_perf_benchmark.py::test_exec_cost_real_sdk_paths_are_equivalent_and_isolated",
)


def outcome(result: dict[str, Any]) -> dict[str, Any]:
    # No command arguments, output text, environment, paths or credentials.
    return {key: result.get(key) for key in (
        "ok", "capture_complete", "timed_out", "exit_code", "duration_ms", "process_ownership",
    )}


class Probe:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Iterator[None]:
        from core import executor
        from scripts import perf_benchmark as benchmark
        from tools.terminal import registry

        original_terminal = registry.run_bounded
        original_benchmark = benchmark.run_bounded
        original_claims = registry._managed_command_claims
        original_timing = executor.timing_span

        @contextmanager
        def claims(*args: Any, **kwargs: Any) -> Iterator[float]:
            start = time.monotonic()
            with original_claims(*args, **kwargs) as remaining:
                self.records.append({"stage": "admission", "elapsed_ms": round((time.monotonic()-start)*1000, 3),
                                     "remaining_seconds": remaining})
                yield remaining

        @contextmanager
        def timing(name: str, *args: Any, **kwargs: Any) -> Iterator[Any]:
            start = time.monotonic()
            try:
                with original_timing(name, *args, **kwargs) as span:
                    yield span
            finally:
                if name in {"process_spawn", "process_execution", "process_drain", "output_delivery"}:
                    self.records.append({"stage": name, "elapsed_ms": round((time.monotonic()-start)*1000, 3)})

        def terminal(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = original_terminal(*args, **kwargs)
            self.records.append({"stage": "terminal_result", "timeout_seconds": kwargs["timeout_sec"], **outcome(result)})
            return result

        def bench(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = original_benchmark(*args, **kwargs)
            stderr = result.get("stderr", {}).get("text", "")
            # Only the fixed workload and class emitted by this exact synthetic
            # benchmark. Do not copy raw child stdout/stderr into the report.
            failure = re.search(
                r"Non-equivalent benchmark sample: (read|search|edit|short|medium)/([a-z]+) ([A-Za-z]+)", stderr,
            )
            self.records.append({"stage": "benchmark_result", "timeout_seconds": kwargs["timeout_sec"], **outcome(result),
                                 "failed_case": list(failure.groups()) if failure else None})
            return result

        self.records.append({"stage": "test", "nodeid": item.nodeid})
        with (
            patch.object(registry, "_managed_command_claims", claims),
            patch.object(registry, "run_bounded", terminal),
            patch.object(executor, "timing_span", timing),
            patch.object(benchmark, "run_bounded", bench),
        ):
            yield


def startup_timeout_state(pid: int) -> dict[str, Any]:
    """Only numeric usage and kernel wait categories from our synthetic child."""
    import psutil

    result: dict[str, Any] = {}
    try:
        process = psutil.Process(pid)
        cpu = process.cpu_times()
        result.update(status=process.status(), cpu_seconds=round(cpu.user + cpu.system, 3),
                      threads=process.num_threads(), rss_bytes=process.memory_info().rss)
    except psutil.Error:
        return result
    if sys.platform == "linux":
        waits: dict[str, int] = {}
        for task in sorted(Path(f"/proc/{pid}/task").glob("[0-9]*"))[:64]:
            try:
                name = (task / "wchan").read_text(encoding="ascii").strip()
            except (OSError, UnicodeError):
                continue
            if re.fullmatch(r"[a-zA-Z0-9_]{1,80}", name):
                waits[name] = waits.get(name, 0) + 1
        result["kernel_wait_counts"] = waits
    return result


def measure_startup(cache: Path | None, *, executable: str, script: str, cwd: Path | None = None) -> dict[str, Any]:
    """Measure a synthetic launcher independently, not a release gate.

    Use a private cache and preserve the original 3s classification without
    killing the first optimization early. The 15s ceiling is diagnostic only.
    """
    before = cache.is_file() if cache is not None else None
    env = dict(os.environ)
    if cache is not None:
        env["PSModuleAnalysisCachePath"] = str(cache)
    start = time.monotonic()
    proc = subprocess.Popen(
        [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=os.name != "nt",
    )
    state: dict[str, Any] = {}
    output_seen = False
    try:
        try:
            stdout, _ = proc.communicate(timeout=15)
            code, effect, timeout = proc.returncode, stdout.strip() == b"independent", False
            output_seen = effect
        except subprocess.TimeoutExpired as exc:
            code, effect, timeout = None, False, True
            output_seen = (exc.stdout or b"").strip() == b"independent"
            state = startup_timeout_state(proc.pid)
    finally:
        if proc.poll() is None:
            # This exact probe owns a fresh process/session. Never kill by
            # executable name or affect the runner's other processes.
            if sys.platform == "linux":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            # Windows' timeout exception may omit output still in its
            # pipe-reader thread. Drain only the terminated owned process.
            stdout, _ = proc.communicate(timeout=3)
            output_seen = output_seen or stdout.strip() == b"independent"
    elapsed = time.monotonic() - start
    return {"cache_existed_before": before, "cache_exists_after": cache.is_file() if cache is not None else None,
            "exit_code": code, "effect_verified": effect, "measurement_timed_out": timeout,
            "met_original_3s_budget": code == 0 and effect and not timeout and elapsed < 3,
            "elapsed_ms": round(elapsed * 1000, 3), "expected_output_seen": output_seen,
            "timeout_state": state}


def compare_startup(output: Path, executable: str) -> dict[str, Any]:
    # The runner has already exercised the original exact-source tests.
    # This compares cold/warm module caches, not a cold OS or .NET process.
    directory = output / "startup-controls"
    directory.mkdir(exist_ok=False)
    results = {}
    for kind, script in (("cmdlet", "echo independent"), ("direct_console", "[Console]::WriteLine('independent')")):
        cache = directory / f"{kind}.cache"
        results[kind] = {
            "first": measure_startup(cache, executable=executable, script=script),
            "second": measure_startup(cache, executable=executable, script=script),
        }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--control", choices=("original", "raw-first"), default="original")
    args = parser.parse_args()
    if (sys.platform != "linux" or platform.machine() != "aarch64"
            or os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("Dedicated hosted Linux ARM64 diagnostic only")
    if not re.fullmatch(r"[a-f0-9]{40}", args.sha):
        raise ValueError("Exact base SHA required")
    root, output = args.checkout.resolve(strict=True), args.output.resolve()
    temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    if output == temp or not output.is_relative_to(temp) or output.is_relative_to(root):
        raise ValueError("Diagnostic evidence must be new runner temporary storage")
    os.chdir(root)
    sys.path.insert(0, str(root))

    def git(*command: str) -> str:
        return subprocess.check_output(["git", *command], cwd=root, text=True, timeout=30).strip()

    if git("rev-parse", "HEAD") != args.sha or git("status", "--porcelain"):
        raise RuntimeError("Diagnostic checkout identity mismatch")
    if os.getenv("CP_TEST_NATIVE_BACKEND") != "rust":
        raise RuntimeError("Match the original explicit Rust acceptance environment")
    if not shutil.which("pwsh"):
        raise RuntimeError("PowerShell unavailable on the diagnostic host")
    output.mkdir(exist_ok=False)
    raw_first = None
    if args.control == "raw-first":
        # Observe the cold exact command outside MCP, then exercise the
        # unchanged tests once. This lane is a control, never acceptance.
        cwd = output / "raw-first-cwd"
        cwd.mkdir()
        raw_first = measure_startup(None, executable="pwsh", script="echo independent", cwd=cwd)
        print(json.dumps({"raw_first": raw_first}), flush=True)
    probe = Probe()
    code = pytest.main(["-o", "addopts=", "-q", "--tb=short", f"--basetemp={output / 'fixtures'}",
                        f"--junitxml={output / 'junit.xml'}", *TESTS], plugins=[probe])
    # A single warm follow-up isolates raw launcher cost; not a retry or
    # replacement for the first two exact tests.
    start = time.monotonic()
    try:
        raw = subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "echo independent"],
                             capture_output=True, timeout=3, check=False)
        raw_result: dict[str, Any] = {
            "exit_code": raw.returncode, "timed_out": False, "effect_verified": raw.stdout.strip() == b"independent",
        }
    except subprocess.TimeoutExpired:
        raw_result = {"exit_code": None, "timed_out": True, "effect_verified": False}
    startup_controls = compare_startup(output, "pwsh")
    unchanged = git("rev-parse", "HEAD") == args.sha and not git("status", "--porcelain")
    report = {"source": args.sha, "tree": git("rev-parse", "HEAD^{tree}"), "machine": platform.machine(),
              "python": platform.python_version(), "pytest_exit": int(code), "source_unchanged": unchanged,
              "records": probe.records, "warm_raw_powershell": {**raw_result, "elapsed_ms": round((time.monotonic()-start)*1000, 3)},
              "control": args.control, "raw_first": raw_first,
              "private_cache_startup_controls": startup_controls, "release_acceptance": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)
    return int(code) if unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
