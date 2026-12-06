from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from core.transport_health import classify_transport_health

NOW = 2_000_000_000.0


def _iso(age_seconds: float) -> str:
    return datetime.fromtimestamp(NOW - age_seconds, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _payload(
    *,
    poll_age: float = 1.0,
    consecutive_failures: int = 0,
    control_state: str = "polling",
    control_status: str = "ok",
    queue_depth: int = 0,
    queue_capacity: int = 20,
    queue_state: str = "available",
    queue_status: str = "ok",
    dispatcher_status: str = "ok",
    dispatcher_state: str = "accepting",
    accepting: bool = True,
    dispatcher_active: int = 0,
    response_status: str = "ok",
    response_state: str = "accepted",
    response_in_progress: int = 0,
    last_enqueue_age: float = 1.0,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "live": True,
        "ready": True,
        "runtime": {
            "instance_id": "runtime-1",
            "version": "0.0.15",
            "uptime_seconds": 7200,
            "lifecycle": "running",
        },
        "components": {
            "control-plane": {
                "status": control_status,
                "state": control_state,
                "details": {
                    "last_attempt": _iso(poll_age),
                    "last_success": _iso(poll_age),
                    "last_error": None,
                    "consecutive_failures": consecutive_failures,
                    "current_poll_age_seconds": poll_age,
                    "configured_wait_seconds": 30,
                    "effective_wait_seconds": 30,
                    "deadline_seconds": 35,
                },
            },
            "queue": {
                "status": queue_status,
                "state": queue_state,
                "details": {
                    "depth": queue_depth,
                    "capacity": queue_capacity,
                    "last_enqueue": _iso(last_enqueue_age),
                    "last_dequeue": _iso(last_enqueue_age),
                    "backpressure_seconds": 0,
                },
            },
            "dispatcher": {
                "status": dispatcher_status,
                "state": dispatcher_state,
                "details": {
                    "active": dispatcher_active,
                    "pool_limit": 10,
                    "last_start": _iso(1),
                    "last_completion": _iso(1),
                    "oldest_active_age_seconds": 0,
                    "accepting": accepting,
                },
            },
            "response-delivery": {
                "status": response_status,
                "state": response_state,
                "details": {
                    "in_progress": response_in_progress,
                    "last_accepted": _iso(1),
                    "last_completed": _iso(1),
                    "disposition": "accepted",
                    "http_status": 200,
                },
            },
        },
    }


def _classify(
    payload: dict[str, object] | None,
    *,
    activity: dict[str, object] | None = None,
    ready: bool | None = True,
    tunnel_mode: bool = True,
    initial_failure_age_sec: float | None = None,
) -> dict[str, object]:
    return classify_transport_health(
        payload,
        tool_activity=activity,
        ready=ready,
        tunnel_mode=tunnel_mode,
        now=NOW,
        poll_stall_grace_sec=10,
        upstream_idle_sec=300,
        mcp_tool_stall_sec=3600,
        initial_failure_age_sec=initial_failure_age_sec,
    )


def test_healthy_poll_is_not_restartable() -> None:
    result = _classify(_payload())
    assert result["diagnosis"] == "HEALTHY"
    assert result["restart_recommended"] is False
    assert result["control_plane"]["stall_threshold_seconds"] == 45.0  # type: ignore[index]


def test_upstream_idle_is_distinct_from_local_failure() -> None:
    activity: dict[str, object] = {
        "active_calls": 0,
        "last_received_at": NOW - 700,
        "last_completed_at": NOW - 699,
    }
    result = _classify(_payload(last_enqueue_age=700), activity=activity)
    assert result["diagnosis"] == "UPSTREAM_IDLE"
    assert result["severity"] == "info"
    assert result["restart_recommended"] is False


def test_poll_stall_uses_deadline_plus_grace() -> None:
    result = _classify(_payload(poll_age=46))
    assert result["diagnosis"] == "POLL_STALLED"
    assert result["restart_recommended"] is True


@pytest.mark.parametrize("kind", ["active_call", "queued", "dispatching", "delivering", "retry_after", "missing_idle_evidence"])
def test_stale_poll_does_not_restart_without_safe_recovery_evidence(kind: str) -> None:
    payload = _payload(poll_age=120)
    activity: dict[str, object] | None = None
    if kind == "active_call":
        activity = {"active_calls": 1}
    elif kind == "queued":
        payload["components"]["queue"]["details"]["depth"] = 1
    elif kind == "dispatching":
        payload["components"]["dispatcher"]["details"]["active"] = 1
    elif kind == "delivering":
        payload["components"]["response-delivery"]["details"]["in_progress"] = 1
    elif kind == "retry_after":
        payload["components"]["control-plane"]["details"].update(
            last_error=_iso(1), next_retry=_iso(-120),
        )
    else:
        payload["components"]["queue"]["details"].pop("depth")
    result = _classify(payload, activity=activity)
    assert result["diagnosis"] == "POLL_STALLED"
    assert result["restart_recommended"] is False


def test_queue_backpressure_takes_precedence_over_stale_poll() -> None:
    result = _classify(
        _payload(
            poll_age=90,
            queue_depth=20,
            queue_capacity=20,
            queue_state="full",
            queue_status="warning",
        )
    )
    assert result["diagnosis"] == "QUEUE_BACKPRESSURE"
    assert result["restart_recommended"] is False


def test_control_plane_backoff_without_stall_is_not_restartable() -> None:
    result = _classify(
        _payload(
            poll_age=10,
            consecutive_failures=2,
            control_state="backoff",
            control_status="warning",
        )
    )
    assert result["diagnosis"] == "CONTROL_PLANE_BACKOFF"
    assert result["restart_recommended"] is False


def test_dispatch_and_response_failures_remain_distinct() -> None:
    dispatch = _classify(
        _payload(dispatcher_status="error", dispatcher_state="stalled", accepting=False)
    )
    assert dispatch["diagnosis"] == "DISPATCH_STALLED"

    response = _classify(_payload(response_status="error", response_state="failed"))
    assert response["diagnosis"] == "RESPONSE_DELIVERY_STALLED"


def test_long_active_mcp_call_is_diagnostic_only() -> None:
    activity: dict[str, object] = {
        "active_calls": 1,
        "oldest_active_started_at": NOW - 4000,
        "last_received_at": NOW - 4000,
    }
    result = _classify(_payload(last_enqueue_age=4000), activity=activity)
    assert result["diagnosis"] == "MCP_STALLED"
    assert result["restart_recommended"] is False


def test_local_and_unknown_modes_fail_safe() -> None:
    local = _classify(None, ready=None, tunnel_mode=False)
    assert local["diagnosis"] == "LOCAL_MODE"
    assert local["restart_recommended"] is False

    unknown = _classify(None)
    assert unknown["diagnosis"] == "UNKNOWN"
    assert unknown["restart_recommended"] is False


@pytest.mark.parametrize("state", ["backoff", "polling", "stopped", "idle"])
def test_sustained_poll_outage_survives_reset_of_current_attempt(state: str) -> None:
    payload = _payload(
        poll_age=0, control_state=state,
        consecutive_failures=3 if state in {"backoff", "polling"} else 0,
    )
    details = payload["components"]["control-plane"]["details"]
    details["last_success"] = _iso(240)
    result = _classify(payload)
    assert result["diagnosis"] == "POLL_OUTAGE"
    assert result["restart_recommended"] is True
    assert result["control_plane"]["last_success_age_seconds"] == 240  # type: ignore[index]


def test_new_runtime_with_no_success_can_recover_after_repeated_failures() -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"].pop("last_success")
    payload["components"]["response-delivery"] = {
        "status": "unknown", "state": "not_observed", "details": {"in_progress": 0},
    }
    # An old process may have only just begun attempting to poll.
    assert _classify(payload)["restart_recommended"] is False
    assert _classify(payload, initial_failure_age_sec=20)["restart_recommended"] is False
    result = _classify(payload, initial_failure_age_sec=240)
    assert result["diagnosis"] == "POLL_OUTAGE"
    assert result["restart_recommended"] is True


@pytest.mark.parametrize("status", [401, 403, 404, 429])
def test_outage_does_not_restart_for_client_http_errors(status: int) -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"].update(
        last_success=_iso(240), http_status=status,
    )
    result = _classify(payload)
    assert result["diagnosis"] == ("CONTROL_PLANE_THROTTLED" if status == 429 else "CONTROL_PLANE_REJECTED")
    assert result["restart_recommended"] is False


@pytest.mark.parametrize("state", ["backoff", "polling"])
def test_network_outage_with_live_retry_does_not_restart(state: str) -> None:
    payload = _payload(poll_age=0, consecutive_failures=4, control_state=state)
    payload["components"]["control-plane"]["details"].update(
        last_success=_iso(240), last_attempt=_iso(5), failure_category="network_error",
    )
    result = _classify(payload)
    assert result["diagnosis"] == "POLL_OUTAGE"
    assert result["restart_recommended"] is False
    assert "network" in str(result["reason"]).lower()


def test_network_error_does_not_mask_abandoned_poller() -> None:
    payload = _payload(poll_age=0, consecutive_failures=4, control_state="stopped")
    payload["components"]["control-plane"]["details"].update(
        last_success=_iso(240), last_attempt=_iso(240), failure_category="network_error",
    )
    assert _classify(payload)["restart_recommended"] is True


def test_outage_honors_long_server_retry_window() -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"].update(
        last_success=_iso(240), next_retry=_iso(-120),
    )
    assert _classify(payload)["restart_recommended"] is False
    # Still respect a long Retry-After even in its final second.
    payload["components"]["control-plane"]["details"].update(
        last_error=_iso(120), next_retry=_iso(-1),
    )
    assert _classify(payload)["restart_recommended"] is False
    # A normal short retry window does not mask a sustained outage.
    payload["components"]["control-plane"]["details"].update(
        last_error=_iso(1), next_retry=_iso(-1),
    )
    assert _classify(payload)["restart_recommended"] is True


@pytest.mark.parametrize("component,field", [
    ("queue", "depth"), ("dispatcher", "active"), ("response-delivery", "in_progress"),
])
def test_outage_requires_explicit_idle_component_evidence(component: str, field: str) -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"]["last_success"] = _iso(240)
    payload["components"][component]["details"].pop(field)
    assert _classify(payload)["restart_recommended"] is False
    payload["components"][component]["details"][field] = 1
    assert _classify(payload)["restart_recommended"] is False


def test_outage_does_not_interrupt_active_tool_or_uncertain_response() -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"]["last_success"] = _iso(240)
    assert _classify(payload, activity={"active_calls": 1})["restart_recommended"] is False
    assert _classify(payload, activity={"active_calls": "invalid"})["restart_recommended"] is False
    payload["components"]["response-delivery"].update(status="degraded", state="failed")
    assert _classify(payload)["diagnosis"] == "RESPONSE_DELIVERY_STALLED"
    assert _classify(payload)["restart_recommended"] is False


def test_recent_success_and_normal_idle_are_not_outages() -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"]["last_success"] = _iso(15)
    assert _classify(payload)["restart_recommended"] is False
    payload = _payload(poll_age=0, control_state="idle", last_enqueue_age=900)
    result = _classify(payload)
    assert result["diagnosis"] == "UPSTREAM_IDLE"
    assert result["restart_recommended"] is False


def test_invalid_success_timestamp_is_not_evidence_of_never_succeeded() -> None:
    payload = _payload(poll_age=0, consecutive_failures=3, control_state="backoff")
    payload["components"]["control-plane"]["details"]["last_success"] = "invalid"
    assert _classify(payload)["restart_recommended"] is False


def test_missing_component_data_does_not_report_healthy() -> None:
    assert _classify({})["diagnosis"] == "UNKNOWN"
    payload = _payload()
    del payload["components"]["control-plane"]
    assert _classify(payload)["diagnosis"] == "UNKNOWN"
    assert _classify(payload)["restart_recommended"] is False


def test_previous_dispatch_failure_does_not_mask_sustained_poll_outage() -> None:
    payload = _payload(
        poll_age=0, consecutive_failures=4, control_state="backoff",
        dispatcher_status="degraded", dispatcher_state="accepting", accepting=True,
    )
    payload["components"]["control-plane"]["details"]["last_success"] = _iso(240)
    assert _classify(payload)["diagnosis"] == "POLL_OUTAGE"
    assert _classify(payload)["restart_recommended"] is True
    payload["components"]["response-delivery"]["state"] = "deadline_dropped"
    assert _classify(payload)["restart_recommended"] is False


def test_repeated_http_rejection_is_not_hidden_by_failed_response() -> None:
    # Observed incident shape: readiness remained true, poll age reset to zero
    # in backoff and response delivery retained a historical HTTP rejection.
    payload = _payload(
        poll_age=0, consecutive_failures=253, control_state="backoff", control_status="degraded",
        dispatcher_status="degraded", response_status="degraded", response_state="failed",
    )
    payload["components"]["control-plane"]["details"].update(
        last_success=_iso(2520), http_status=403, failure_category="http_error",
    )
    payload["components"]["response-delivery"]["details"]["http_status"] = 403
    result = _classify(payload)
    assert result["diagnosis"] == "CONTROL_PLANE_REJECTED"
    assert result["restart_recommended"] is False
    assert result["control_plane"]["http_status"] == 403  # type: ignore[index]
    assert result["response_delivery"]["state"] == "failed"  # type: ignore[index]
    # A recovered poll clears the rejection; the prior uncertain response is
    # still visible and must not be replayed.
    control = payload["components"]["control-plane"]
    control.update(status="ok", state="polling")
    control["details"].update(last_success=_iso(1), http_status=None, consecutive_failures=0)
    assert _classify(payload)["diagnosis"] == "RESPONSE_DELIVERY_STALLED"


def test_stale_poll_with_prior_rejection_still_respects_access_policy() -> None:
    payload = _payload(poll_age=250, consecutive_failures=2)
    payload["components"]["control-plane"]["details"]["http_status"] = 403
    result = _classify(payload)
    assert result["diagnosis"] == "CONTROL_PLANE_REJECTED"
    assert result["restart_recommended"] is False
