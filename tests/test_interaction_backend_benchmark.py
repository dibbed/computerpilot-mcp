from __future__ import annotations

import os
from copy import deepcopy
from io import BytesIO
from typing import Any

import pytest

from scripts.interaction_backend_benchmark import _echo_roundtrip, desktop_transport, pair_order, summary, validate_member


@pytest.mark.parametrize("reply", [b"", b"R" + b"x" * 4095, b"R" + b"y" * 4096])
def test_pipe_probe_requires_ready_and_exact_echo(reply: bytes) -> None:
    with pytest.raises(RuntimeError):
        _echo_roundtrip(BytesIO(), BytesIO(reply))


@pytest.mark.skipif(os.name != "nt", reason="Windows native Job Object transport")
def test_desktop_transport_keeps_warmup_separate() -> None:
    samples = desktop_transport(1, {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))})
    assert [s["warmup"] for s in samples] == [True, False]
    assert all(s["spawn_owned_ms"] > 0 and s["echo_4096_ms"] > 0 for s in samples)


def member(mode: str) -> dict[str, Any]:
    invocation = {"effect_verified": True, "cleanup": True, "effect_value": "seed", "total_ms": 10,
                  "open_observe_ms": 3, "act_verify_ms": 5, "snapshot_bytes": 100, "peak_sampled_tree_rss_bytes": 200,
                  "sampled_tree_cpu_sec": .1, "event_loop_lag_p95_ms": .5}
    return {"backend": {"mode": mode, "selected": mode, "state": "active" if mode == "rust" else "disabled"},
            "seed": "seed", "invocations": [invocation, deepcopy(invocation)]}


def test_alternates_and_keeps_cold_and_second_invocation_separate() -> None:
    assert [pair_order(i) for i in range(4)] == [("python", "rust"), ("rust", "python")] * 2
    python, rust = member("python"), member("rust")
    rust["invocations"][1]["total_ms"] = 8
    for mode, value in (("python", python), ("rust", rust)):
        validate_member(value, mode, "seed")
    result = summary([{"python": python, "rust": rust}])
    assert result["python"]["second"]["total_ms"]["p95"] == 10
    assert result["rust"]["first"]["total_ms"]["p95"] == 10
    assert result["rust"]["second"]["total_ms"]["p95"] == 8


@pytest.mark.parametrize("failure", ["fallback", "wrong_seed", "effect", "cleanup", "bad_metric", "missing_invocation"])
def test_failed_member_cannot_be_compared(failure: str) -> None:
    row = member("rust")
    if failure == "fallback":
        row["backend"]["selected"] = "python"
    elif failure == "wrong_seed":
        row["seed"] = "other"
    elif failure == "effect":
        row["invocations"][0]["effect_value"] = "other"
    elif failure == "cleanup":
        row["invocations"][0]["cleanup"] = False
    elif failure == "bad_metric":
        row["invocations"][0]["total_ms"] = float("nan")
    else:
        row["invocations"].pop()
    with pytest.raises(ValueError):
        validate_member(row, "rust", "seed")
