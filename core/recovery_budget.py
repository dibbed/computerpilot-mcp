"""Bound recovery attempts across child-runtime generations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TransportRecoveryBudget:
    """A circuit breaker owned by the Supervisor, not by each Tunnel process."""

    limit: int = 3
    cooldown_sec: float = 900
    stable_sec: float = 120
    attempts: int = 0
    last_restart: float | None = None
    stable_since: float | None = None
    last_observation: float | None = None

    def can_restart(self, now: float) -> bool:
        return (
            self.attempts < self.limit
            or (self.last_restart is not None
                and now - self.last_restart >= self.cooldown_sec)
        )

    def record_restart(self, now: float) -> None:
        self.attempts += 1
        self.last_restart = now
        self.stable_since = None

    def observe(self, now: float, *, success: bool) -> None:
        previous = self.last_observation
        self.last_observation = now
        if not success:
            self.stable_since = None
            return
        # A long gap (sleep, suspension or missed health samples) is not
        # evidence of continuous connectivity.
        if self.stable_since is None or previous is None or now - previous > 60:
            self.stable_since = now
        if now - self.stable_since >= self.stable_sec:
            self.attempts = 0
            self.last_restart = None

    def snapshot(self, now: float) -> dict[str, int | float | str]:
        allowed = self.can_restart(now)
        remaining = (
            max(0.0, self.cooldown_sec - (now - self.last_restart))
            if self.attempts >= self.limit and self.last_restart is not None
            else 0.0
        )
        return {
            "state": "closed" if self.attempts < self.limit else "half_open" if allowed else "open",
            "attempts": self.attempts,
            "limit": self.limit,
            "retry_after_seconds": remaining,
        }
