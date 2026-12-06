"""Pure classification helpers for Secure Tunnel transport health snapshots."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

TRANSPORT_SCHEMA_VERSION = 1


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value) if value is not None else None
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number is not None and math.isfinite(number) else None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _epoch(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _number(value)
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _component(payload: dict[str, Any], name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    components = _mapping(payload.get("components"))
    component = _mapping(components.get(name))
    return component, _mapping(component.get("details"))


def _age(now: float, value: Any) -> float | None:
    timestamp = _epoch(value)
    return max(now - timestamp, 0.0) if timestamp is not None else None


def initial_poll_failure_instance(payload: dict[str, Any] | None) -> str | None:
    """Identify a runtime with observed failures but no successful poll yet."""
    if payload is None:
        return None
    runtime = _mapping(payload.get("runtime"))
    instance = runtime.get("instance_id")
    control, details = _component(payload, "control-plane")
    state = str(control.get("state") or "")
    failures = _integer(details.get("consecutive_failures")) or 0
    if (
        isinstance(instance, str) and instance
        and runtime.get("lifecycle") == "running"
        and details.get("last_success") is None
        and _epoch(details.get("last_attempt")) is not None
        and (state == "stopped" or (state in {"polling", "backoff"} and failures >= 2))
    ):
        return instance
    return None


def classify_transport_health(
    payload: dict[str, Any] | None,
    *,
    tool_activity: dict[str, Any] | None,
    ready: bool | None,
    tunnel_mode: bool,
    now: float,
    poll_stall_grace_sec: float,
    upstream_idle_sec: float,
    mcp_tool_stall_sec: float,
    poll_outage_sec: float = 180,
    initial_failure_age_sec: float | None = None,
) -> dict[str, Any]:
    """Return a compact diagnosis without inventing transport state.

    Distinguish a stuck individual poll from sustained loss of successful polls.
    Queue pressure, active calls, uncertain delivery and upstream retry limits
    must not turn a connectivity diagnosis into an unsafe recovery request.
    """

    activity = _mapping(tool_activity)
    base: dict[str, Any] = {
        "schema_version": TRANSPORT_SCHEMA_VERSION,
        "observed_at": now,
        "tunnel_mode": tunnel_mode,
        "ready": ready,
        "restart_recommended": False,
        "tool_activity": activity,
    }
    if not tunnel_mode:
        return {
            **base,
            "diagnosis": "LOCAL_MODE",
            "severity": "ok",
            "reason": "Secure Tunnel transport is not active in local HTTP mode.",
        }
    if payload is None:
        return {
            **base,
            "diagnosis": "UNKNOWN",
            "severity": "warn",
            "reason": "Detailed Secure Tunnel health is unavailable; readiness alone is not enough to classify polling.",
        }

    control, control_details = _component(payload, "control-plane")
    queue, queue_details = _component(payload, "queue")
    dispatcher, dispatcher_details = _component(payload, "dispatcher")
    response, response_details = _component(payload, "response-delivery")
    runtime = _mapping(payload.get("runtime"))

    poll_age = _number(control_details.get("current_poll_age_seconds"))
    deadline = _number(control_details.get("deadline_seconds"))
    effective_wait = _number(control_details.get("effective_wait_seconds"))
    configured_wait = _number(control_details.get("configured_wait_seconds"))
    threshold_base = max(
        [value for value in (deadline, effective_wait, configured_wait) if value is not None],
        default=30.0,
    )
    poll_stall_threshold = threshold_base + max(poll_stall_grace_sec, 0.0)
    consecutive_failures = _integer(control_details.get("consecutive_failures")) or 0

    queue_depth = _integer(queue_details.get("depth")) or 0
    queue_capacity = _integer(queue_details.get("capacity"))
    queue_full = queue_capacity is not None and queue_capacity > 0 and queue_depth >= queue_capacity
    queue_state = str(queue.get("state") or "")
    queue_status = str(queue.get("status") or "")
    queue_pressured = queue_full or queue_state not in {"", "available"} or queue_status not in {"", "ok"}

    dispatcher_status = str(dispatcher.get("status") or "")
    dispatcher_state = str(dispatcher.get("state") or "")
    accepting = dispatcher_details.get("accepting")
    # In the upstream contract, degraded can mean the previous operation
    # failed, even when the dispatcher is accepting and has no active work.
    dispatcher_historical_failure = (
        dispatcher_status == "degraded" and dispatcher_state == "accepting"
        and accepting is True and _number(dispatcher_details.get("active")) == 0
    )
    dispatcher_bad = (
        (dispatcher_status not in {"", "ok"} and not dispatcher_historical_failure)
        or dispatcher_state not in {"", "accepting"}
        or accepting is False
    )

    response_status = str(response.get("status") or "")
    response_state = str(response.get("state") or "")
    # v0.0.21 reports unknown/not_observed before the first response. This
    # is normal, not a delivery failure that should mask control-plane evidence.
    response_unobserved = response_status == "unknown" and response_state == "not_observed"
    response_bad = (response_status not in {"", "ok"} and not response_unobserved) or response_state in {
        "failed",
        "stalled",
        "rejected",
        "unavailable",
    }

    control_status = str(control.get("status") or "")
    control_state = str(control.get("state") or "")
    poll_stale = poll_age is not None and poll_age > poll_stall_threshold
    control_backoff = (
        consecutive_failures > 0
        or control_status not in {"", "ok"}
        or control_state not in {"", "polling", "idle"}
    )
    success_age = _age(now, control_details.get("last_success"))
    retry_at = _epoch(control_details.get("next_retry"))
    last_error_at = _epoch(control_details.get("last_error"))
    http_status = _integer(control_details.get("http_status"))
    # A new attempt resets current_poll_age_seconds; backoff and stopped report
    # zero. Use the last successful poll (including empty polls) independently.
    outage_threshold = max(poll_outage_sec, 2 * poll_stall_threshold)
    # Process uptime is not failure duration: startup gates may delay the
    # first poll. With no prior success, use continuous supervisor observations
    # of the same failing runtime, measured on the monotonic clock.
    initial_age = _number(initial_failure_age_sec)
    outage_age = (
        max(0.0, initial_age)
        if initial_age is not None and initial_poll_failure_instance(payload) is not None
        else success_age
    )
    outage_observed = (
        outage_age is not None
        and outage_age >= outage_threshold
        and (consecutive_failures >= 2 or control_state == "stopped"
             or (control_state == "idle" and success_age is not None))
        and control_state in {"polling", "backoff", "idle", "stopped"}
    )
    # Explicit client errors and long server-directed retry windows cannot be
    # repaired by restarting a local process. Honor them rather than looping.
    client_rejection = http_status is not None and 400 <= http_status < 500 and http_status != 408
    retry_blocked = (
        client_rejection
        or (
            retry_at is not None and retry_at > now
            and (last_error_at is None or retry_at - last_error_at > 10.0)
        )
    )

    # A recent attempt with a network error is evidence from the tunnel's
    # actual transport, not from a possibly different system proxy. Let its
    # own retry loop recover; a stopped or genuinely stuck poller can still
    # qualify for bounded recovery.
    attempt_age = _age(now, control_details.get("last_attempt"))
    network_retry_active = (
        control_details.get("failure_category") in ("network_error", "timeout")
        and consecutive_failures > 0
        and control_state in {"polling", "backoff"}
        and not poll_stale
        and attempt_age is not None
        and attempt_age <= poll_stall_threshold
    )

    active_calls = _integer(activity.get("active_calls")) or 0
    active_age = _age(now, activity.get("oldest_active_started_at"))
    mcp_stalled = active_calls > 0 and active_age is not None and active_age > mcp_tool_stall_sec

    last_enqueue_age = _age(now, queue_details.get("last_enqueue"))
    last_tool_age = _age(now, activity.get("last_received_at"))
    idle_candidates = [value for value in (last_enqueue_age, last_tool_age) if value is not None]
    upstream_idle_age = min(idle_candidates) if idle_candidates else None
    dispatcher_active = _integer(dispatcher_details.get("active")) or 0
    response_in_progress = _integer(response_details.get("in_progress")) or 0
    idle_for_recovery = (
        queue_status == "ok" and queue_state == "available"
        and _number(queue_details.get("depth")) == 0
        and (dispatcher_status == "ok" or dispatcher_historical_failure)
        and dispatcher_state == "accepting" and accepting is True
        and _number(dispatcher_details.get("active")) == 0
        and ((response_status == "ok" and response_state == "accepted") or response_unobserved)
        and _number(response_details.get("in_progress")) == 0
        and (not activity or _number(activity.get("active_calls")) == 0)
        and runtime.get("lifecycle") == "running"
        and isinstance(runtime.get("instance_id"), str) and bool(runtime["instance_id"])
    )
    upstream_idle = (
        upstream_idle_age is not None
        and upstream_idle_age >= upstream_idle_sec
        and queue_depth == 0
        and dispatcher_active == 0
        and response_in_progress == 0
        and not control_backoff
        and not poll_stale
    )

    diagnosis = "HEALTHY"
    severity = "ok"
    reason = "Control-plane polling and local transport components are healthy."
    restart_recommended = False
    if ready is False:
        diagnosis = "TUNNEL_UNAVAILABLE"
        severity = "bad"
        reason = "The Secure Tunnel readiness endpoint is not healthy."
    elif client_rejection and consecutive_failures > 0:
        # The poller's last observed HTTP failure is stronger connectivity
        # evidence than historical dispatcher/delivery status. Preserve that
        # evidence below, but do not restart to overcome upstream rejection.
        diagnosis = "CONTROL_PLANE_THROTTLED" if http_status == 429 else "CONTROL_PLANE_REJECTED"
        severity = "warn" if http_status == 429 else "bad"
        reason = (
            f"The control plane rejected polling (HTTP {http_status}). "
            "Automatic restart is not a remedy; respect the upstream retry and access policy."
        )
    elif not all((control_state, control_status, control_details, queue_status, dispatcher_status, response_status)):
        diagnosis = "UNKNOWN"
        severity = "warn"
        reason = "Detailed Secure Tunnel component evidence is incomplete; connectivity is unverified."
    elif queue_pressured:
        diagnosis = "QUEUE_BACKPRESSURE"
        severity = "warn"
        reason = "The Secure Tunnel queue is applying backpressure; polling may pause intentionally."
    elif response_bad:
        diagnosis = "RESPONSE_DELIVERY_STALLED"
        severity = "bad"
        reason = "The response-delivery component is not in a healthy accepted state."
    elif dispatcher_bad:
        diagnosis = "DISPATCH_STALLED"
        severity = "bad"
        reason = "The dispatcher is not accepting work normally."
    elif poll_stale:
        diagnosis = "POLL_STALLED"
        severity = "bad"
        reason = (
            f"Control-plane poll age {poll_age:.1f}s exceeded the derived "
            f"{poll_stall_threshold:.1f}s stall threshold."
        )
        restart_recommended = idle_for_recovery and not retry_blocked
        if retry_blocked:
            reason += " Respecting control-plane HTTP error or retry window."
        elif not idle_for_recovery:
            reason += " Waiting for explicit idle transport evidence."
    elif outage_observed and outage_age is not None:
        diagnosis = "POLL_OUTAGE"
        severity = "bad"
        reason = (
            f"No successful control-plane poll for {outage_age:.1f}s "
            f"(threshold {outage_threshold:.1f}s; state {control_state})."
        )
        restart_recommended = idle_for_recovery and not retry_blocked and not network_retry_active
        if retry_blocked:
            reason += " Respecting control-plane HTTP error or retry window."
        elif network_retry_active:
            reason += " Network failure with active upstream retries; waiting for connectivity."
        elif not idle_for_recovery:
            reason += " Waiting for explicit idle transport evidence."
    elif control_backoff:
        diagnosis = "CONTROL_PLANE_BACKOFF"
        severity = "warn"
        reason = "Control-plane polling reports failures/backoff but has not crossed the stall threshold."
    elif mcp_stalled:
        diagnosis = "MCP_STALLED"
        severity = "warn"
        reason = "At least one MCP tool call has remained active beyond the configured diagnostic threshold."
    elif upstream_idle:
        diagnosis = "UPSTREAM_IDLE"
        severity = "info"
        reason = "Polling is healthy, but no new upstream command has reached the local transport recently."

    return {
        **base,
        "diagnosis": diagnosis,
        "severity": severity,
        "reason": reason,
        "restart_recommended": restart_recommended,
        "runtime": {
            "instance_id": runtime.get("instance_id"),
            "version": runtime.get("version"),
            "uptime_seconds": _number(runtime.get("uptime_seconds")),
            "lifecycle": runtime.get("lifecycle"),
        },
        "control_plane": {
            "status": control_status or None,
            "state": control_state or None,
            "last_attempt": control_details.get("last_attempt"),
            "last_success": control_details.get("last_success"),
            "last_error": control_details.get("last_error"),
            "consecutive_failures": consecutive_failures,
            "current_poll_age_seconds": poll_age,
            "configured_wait_seconds": configured_wait,
            "effective_wait_seconds": effective_wait,
            "deadline_seconds": deadline,
            "stall_threshold_seconds": poll_stall_threshold,
            "last_success_age_seconds": success_age,
            "outage_age_seconds": outage_age,
            "outage_threshold_seconds": outage_threshold,
            "next_retry": control_details.get("next_retry"),
            "http_status": http_status,
            "failure_category": control_details.get("failure_category"),
        },
        "queue": {
            "status": queue_status or None,
            "state": queue_state or None,
            "depth": queue_depth,
            "capacity": queue_capacity,
            "last_enqueue": queue_details.get("last_enqueue"),
            "last_dequeue": queue_details.get("last_dequeue"),
            "backpressure_seconds": _number(queue_details.get("backpressure_seconds")),
        },
        "dispatcher": {
            "status": dispatcher_status or None,
            "state": dispatcher_state or None,
            "active": dispatcher_active,
            "pool_limit": _integer(dispatcher_details.get("pool_limit")),
            "last_start": dispatcher_details.get("last_start"),
            "last_completion": dispatcher_details.get("last_completion"),
            "oldest_active_age_seconds": _number(dispatcher_details.get("oldest_active_age_seconds")),
            "accepting": accepting if isinstance(accepting, bool) else None,
        },
        "response_delivery": {
            "status": response_status or None,
            "state": response_state or None,
            "in_progress": response_in_progress,
            "last_accepted": response_details.get("last_accepted"),
            "last_completed": response_details.get("last_completed"),
            "disposition": response_details.get("disposition"),
            "http_status": _integer(response_details.get("http_status")),
        },
        "diagnostic_ages": {
            "last_enqueue_seconds": last_enqueue_age,
            "last_tool_received_seconds": last_tool_age,
            "oldest_active_tool_seconds": active_age,
            "upstream_idle_seconds": upstream_idle_age,
        },
    }
