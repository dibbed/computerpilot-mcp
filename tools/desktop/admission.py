"""Shared desktop-input admission on the existing WorkflowStore resource ledger.

This coordinates ComputerPilot's semantic UIA and legacy input primitives, not
arbitrary host programs or external human input. The desktop remains a single
physical resource across owners and Windows sessions.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from core.resource_claims import ResourceClaim, coordination_claim, managed_resource_claims

DESKTOP_INPUT_CLAIMS = (coordination_claim(), ResourceClaim("desktop", "physical-input", "write"))


@contextmanager
def desktop_input_admission(*, timeout_sec: float = 60.0) -> Iterator[None]:
    with managed_resource_claims(DESKTOP_INPUT_CLAIMS, category="desktop.input", timeout_sec=timeout_sec):
        yield

@contextmanager
def interaction_desktop_admission(*, timeout_sec: float = 60.0) -> Iterator[None]:
    """Classify only proven entry refusals; never downgrade an in-body error."""
    from core.errors import ToolError
    from core.interaction.engine import NotDispatched

    with ExitStack() as stack:
        try:
            stack.enter_context(desktop_input_admission(timeout_sec=timeout_sec))
        except ToolError as exc:
            if exc.code not in {"resource_quarantined", "resource_admission_timeout", "resource_admission_cancelled"}:
                raise
            raise NotDispatched(exc.code, "Desktop resource admission denied before native dispatch.") from None
        yield
