from __future__ import annotations

from native.acceptance import latency_summary


def test_native_acceptance_percentiles_use_observed_tail_samples() -> None:
    samples = [float(value) for value in range(1, 101)]
    summary = latency_summary(samples)
    assert summary["p50_ms"] == 50.5
    assert summary["p95_ms"] == 95.0
    assert summary["p99_ms"] == 99.0
    assert summary["mean_ms"] == 50.5
    assert latency_summary([1.0])["p99_ms"] == 1.0
