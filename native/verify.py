"""Compare experimental Rust wheels with the authoritative Python paths."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import platform
import random
import statistics
import tempfile
import time
from collections.abc import Callable
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any

from core.extensions.transport import BoundedByteFrameReader, FrameDepthExceededError, scan_json_depth
from core.native_acceleration import native_kernels
from tools.filesystem.service import _changed_bytes, atomic_write

native = import_module("computerpilot_native")


def _depth_outcome(function: Callable[[], int]) -> tuple[str, int | str]:
    try:
        return ("ok", function())
    except ValueError as exc:
        return ("depth", str(exc))


def verify() -> dict[str, int]:
    rng = random.Random(42)
    span_cases = depth_cases = 0
    for length in (0, 1, 255, 65_535, 65_536, 65_537, 262_144):
        before = rng.randbytes(length)
        for offset in sorted({0, length // 2, length}):
            for replacement in (b"", b"X", b"XYZ"):
                after = before[:offset] + replacement + before[offset + 1:]
                for left, right in ((before, after), (after, before)):
                    assert native.changed_bytes(left, right) == _changed_bytes(left, right)
                    span_cases += 1
    for _ in range(1_000):
        before = rng.randbytes(rng.randrange(512))
        start = rng.randrange(len(before) + 1)
        end = rng.randrange(start, len(before) + 1)
        after = before[:start] + rng.randbytes(rng.randrange(32)) + before[end:]
        assert native.changed_bytes(before, after) == _changed_bytes(before, after)
        span_cases += 1

    alphabet = ('"', "\\", "{", "}", "[", "]", "a", "🌱")
    for length in range(5):
        for chars in itertools.product(alphabet, repeat=length):
            text = "".join(chars)
            raw = text.encode("utf-8")
            for ceiling in (-1, 0, 1, 2, 32):
                expected = _depth_outcome(partial(scan_json_depth, text, ceiling))
                actual = _depth_outcome(partial(native.scan_json_depth_utf8, raw, ceiling))
                assert actual == expected, (text, ceiling, actual, expected)
                depth_cases += 1
    return {"span_cases": span_cases, "depth_cases": depth_cases}


def _measure(function: Callable[[], int]) -> dict[str, float]:
    for _ in range(3):
        function()
    samples = []
    for _ in range(15):
        start = time.perf_counter_ns()
        function()
        samples.append((time.perf_counter_ns() - start) / 1_000_000)
    samples.sort()
    return {"median_ms": statistics.median(samples), "min_ms": samples[0], "max_ms": samples[-1]}


def _native_depth(text: str) -> int:
    return native.scan_json_depth_utf8(text.encode("utf-8"), 32)


def benchmark() -> dict[str, Any]:
    size = 4 * 1024 * 1024
    before = b"a" * size
    after = before[:size // 2] + b"b" + before[size // 2 + 1:]
    rows = {
        "changed_span_4mib": {
            "python": _measure(lambda: _changed_bytes(before, after)),
            "rust": _measure(lambda: native.changed_bytes(before, after)),
        },
    }
    texts = {
        "json_long_string": '{"payload":"' + "a" * 1_000_000 + '"}',
        "json_dense": "[" + ",".join(["{}"] * 200_000) + "]",
        "json_escapes": '{"payload":"' + '\\"' * 200_000 + '"}',
        "json_unicode": '{"payload":"' + "فارسی🌱" * 50_000 + '"}',
    }
    for name, text in texts.items():
        rows[name] = {
            "python": _measure(partial(scan_json_depth, text)),
            # Include encoding in the timed boundary, since the current caller owns a str.
            "rust": _measure(partial(_native_depth, text)),
        }
    return rows


def verify_runtime() -> None:
    old_mode = os.environ.get("MCP_NATIVE_BACKEND")
    os.environ["MCP_NATIVE_BACKEND"] = "rust"
    try:
        assert native_kernels() is native
        reader = BoundedByteFrameReader(max_json_depth=2)
        assert reader.feed_chunk('{"payload":"فارسی🌱"}\n'.encode()) == ['{"payload":"فارسی🌱"}']
        try:
            reader.feed_chunk(b"[[[]]]\n")
        except FrameDepthExceededError:
            pass
        else:
            raise AssertionError("Native frame accepted excessive nesting")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "span.txt"
            path.write_text("abcde", encoding="utf-8")
            result = atomic_write(
                path, "abXYZde", encoding="utf-8", create_parents=False, backup=False, validate_python=False,
            )
            assert result["bytes_changed"] == 3
            assert path.read_text(encoding="utf-8") == "abXYZde"
    finally:
        if old_mode is None:
            os.environ.pop("MCP_NATIVE_BACKEND", None)
        else:
            os.environ["MCP_NATIVE_BACKEND"] = old_mode


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    verify_runtime()
    report = {
        "runtime_opt_in_verified": True,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "verification": verify(),
        "benchmarks": benchmark(),
        "scope": "isolated kernels, not end-to-end MCP performance",
    }
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    print(encoded)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
