"""Shared adaptive launch policy, persisted in the jobs admission transaction."""

from __future__ import annotations

import math
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class HostPressureSample:
    observed_monotonic: float
    cpu_percent: float
    available_bytes: int
    total_bytes: int


class AdaptiveJobCapacity:
    """Optional admission cap; never terminates admitted work."""

    def __init__(self) -> None:
        self.limit: int | None = None
        self.healthy_samples = 0
        self.reason = "unobserved"

    def observe(self, maximum: int, *, cpu_percent: float, available_bytes: int, total_bytes: int) -> int:
        maximum = max(1, maximum)
        current = min(maximum, self.limit if self.limit is not None else maximum)
        if not math.isfinite(cpu_percent) or not 0 <= cpu_percent <= 100 or not 0 <= available_bytes <= total_bytes or total_bytes <= 0:
            self.healthy_samples = 0
            self.reason = "unknown_pressure"
            self.limit = min(current, max(1, maximum // 2))
            return self.limit
        critical = available_bytes < 256 * 1024**2 or available_bytes / total_bytes < .04
        pressured = cpu_percent >= 90 or available_bytes < 512 * 1024**2 or available_bytes / total_bytes < .10
        healthy = cpu_percent < 75 and available_bytes >= 1024**3 and available_bytes / total_bytes >= .15
        if critical:
            current = 1
            self.healthy_samples = 0
            self.reason = "critical_memory"
        elif pressured:
            current = min(current, max(1, maximum // 2))
            self.healthy_samples = 0
            self.reason = "host_pressure"
        elif healthy:
            self.healthy_samples += 1
            if self.healthy_samples >= 3:
                current = min(maximum, current + 1)
                self.healthy_samples = 0
            self.reason = "healthy" if current == maximum else "recovering"
        else:
            self.healthy_samples = 0
            self.reason = "hysteresis"
        self.limit = current
        return current


def apply_adaptive_capacity(db: sqlite3.Connection, maximum: int, sample: HostPressureSample) -> int:
    """Observe pressure and choose a cap inside the caller's writer transaction.

    The singleton is additive and optional; fixed-cap older readers need not
    understand it. Distinct schedulers cannot count the same healthy sample
    more than once or publish a stale increase over a newer pressure decision.
    """
    db.execute(
        "CREATE TABLE IF NOT EXISTS job_adaptive_capacity ("
        "singleton INTEGER PRIMARY KEY CHECK(singleton=1), observed_monotonic REAL NOT NULL, "
        "effective_limit INTEGER NOT NULL, healthy_samples INTEGER NOT NULL, reason TEXT NOT NULL)"
    )
    row = db.execute(
        "SELECT observed_monotonic,effective_limit,healthy_samples,reason "
        "FROM job_adaptive_capacity WHERE singleton=1"
    ).fetchone()
    now = time.monotonic()
    observed = sample.observed_monotonic
    if not math.isfinite(observed) or not 0 <= now - observed <= 30:
        sample = HostPressureSample(now, float("nan"), 0, 0)
        observed = now
    policy = AdaptiveJobCapacity()
    if row is not None:
        previous, cap, healthy_samples, reason = row
        policy.limit = max(1, min(maximum, int(cap)))
        # A monotonic reset after reboot invalidates recovery streaks, but
        # preserves the conservative previous cap until fresh observations.
        if float(previous) <= now:
            if observed < float(previous) + 1.0:
                return policy.limit
            if observed - float(previous) <= 30:
                policy.healthy_samples = int(healthy_samples)
        policy.reason = str(reason)
    effective = policy.observe(
        maximum, cpu_percent=sample.cpu_percent,
        available_bytes=sample.available_bytes, total_bytes=sample.total_bytes,
    )
    db.execute(
        "INSERT INTO job_adaptive_capacity VALUES (1,?,?,?,?) "
        "ON CONFLICT(singleton) DO UPDATE SET observed_monotonic=excluded.observed_monotonic,"
        "effective_limit=excluded.effective_limit,healthy_samples=excluded.healthy_samples,reason=excluded.reason",
        (observed, effective, policy.healthy_samples, policy.reason),
    )
    return effective


def adaptive_capacity_snapshot(path: Path, maximum: int, enabled: bool) -> dict[str, Any]:
    """Read policy metadata without creating a database or sampling the host."""
    if not enabled:
        return {"enabled": False, "configured_limit": maximum, "effective_limit": maximum, "status": "fixed"}
    unobserved = {"enabled": True, "configured_limit": maximum, "effective_limit": None, "status": "unobserved"}
    try:
        if not path.is_file():
            return unobserved
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
            row = db.execute(
                "SELECT observed_monotonic,effective_limit,healthy_samples,reason FROM job_adaptive_capacity WHERE singleton=1"
            ).fetchone()
        if row is None:
            return unobserved
        observed, cap, healthy, reason = row
        age = time.monotonic() - float(observed)
        fresh = math.isfinite(age) and 0 <= age <= 30
        return {
            "enabled": True, "configured_limit": maximum,
            "effective_limit": max(1, min(maximum, int(cap))) if fresh else None,
            "status": "fresh" if fresh else "stale", "healthy_samples": int(healthy),
            "reason": str(reason), "sample_age_sec": round(age, 3) if fresh else None,
        }
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return unobserved
