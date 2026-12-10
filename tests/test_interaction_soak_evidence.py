"""Resource trend reporting is evidence, not proof of a leak-free soak."""
from __future__ import annotations

import pytest

from scripts.interaction_continuous_soak import resource_summary


def test_soak_resource_summary_distinguishes_peak_and_post_cycle_growth() -> None:
    cycles = [
        {"elapsed_seconds": 0.0, "tree_rss_bytes": 1000, "children": 0, "threads": 2, "tree_handles": 20,
         "tree_cpu_seconds": 0.0},
        {"elapsed_seconds": 1800.0, "tree_rss_bytes": 1200, "children": 0, "threads": 2, "tree_handles": 21,
         "tree_cpu_seconds": 10.0},
        {"elapsed_seconds": 3600.0, "tree_rss_bytes": 1400, "children": 0, "threads": 2, "tree_handles": 22,
         "tree_cpu_seconds": 20.0},
    ]
    peak = {**cycles[1], "tree_rss_bytes": 5000, "children": 5}
    report = resource_summary(cycles, [cycles[0], peak, cycles[-1]])
    assert report["peak_sampled_tree_rss_bytes"] == 5000
    assert report["peak_sampled_children"] == 5
    assert report["post_cycle_rss_slope_bytes_per_hour"] == pytest.approx(400.0)
    assert report["post_cycle_handle_slope_per_hour"] == pytest.approx(2.0)
    assert report["post_cycle_samples"] == 3


def test_soak_resource_summary_rejects_missing_or_nonmonotonic_samples() -> None:
    row = {"elapsed_seconds": 1.0, "tree_rss_bytes": 1000, "children": 0, "threads": 2,
           "tree_handles": 20, "tree_cpu_seconds": 0.0}
    with pytest.raises(ValueError):
        resource_summary([row, row], [row])
    with pytest.raises(ValueError):
        resource_summary([], [row])
