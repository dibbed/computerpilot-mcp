"""N00 profiling must exercise the production observation data paths."""

from scripts import interaction_profile


def test_observation_profiles_report_real_operations_and_oracles() -> None:
    workloads = interaction_profile.observation_profiles(2, sizes=(100,))
    assert len(workloads) == 1
    workload = workloads[0]
    assert workload["nodes"] == 100
    assert workload["changed_nodes"] == 10
    assert 0 < workload["delta_bytes"] < workload["target_bytes"]
    assert workload["oracle"] == "exact_reconstruction_and_reference_query"
    operations = workload["operations"]
    assert set(operations) == {
        "query_page", "make_delta", "apply_delta", "serialize", "validate_json",
    }
    for result in operations.values():
        assert result["cold"]["wall_ns"] >= 0
        assert result["warm"]["n"] == 2
        assert len(result["warm"]["samples"]) == 2
        assert result["warm"]["p95_wall_ns"] >= result["warm"]["p50_wall_ns"]
