"""Read-only projection of one immutable bounded observation."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from core.errors import ToolError
from core.interaction.matching import exact_matches
from core.interaction.models import Contract, Locator, Observation, OpaqueId, SurfaceRef, UINode


class ObservationPage(Contract):
    schema_version: Literal[1] = 1
    surface: SurfaceRef
    snapshot_id: OpaqueId
    revision: Annotated[int, Field(ge=1)]
    locator: Locator | None
    offset: Annotated[int, Field(ge=0)]
    total_matches: Annotated[int, Field(ge=0, le=5000)]
    next_offset: Annotated[int | None, Field(ge=0)] = None
    truncated: bool
    nodes: Annotated[tuple[UINode, ...], Field(max_length=500)]


def _validate_query_budget(offset: int, limit: int, max_bytes: int) -> None:
    if (
        type(offset) is not int or not 0 <= offset <= 5000
        or type(limit) is not int or not 1 <= limit <= 500
        or type(max_bytes) is not int or not 1024 <= max_bytes <= 4194304
    ):
        raise ToolError("interaction_invalid_budget", "Query budget is outside supported bounds.")


def page_observation(
    observation: Observation, locator: Locator | None = None,
    *, offset: int = 0, limit: int = 100, max_bytes: int = 262144,
) -> ObservationPage:
    _validate_query_budget(offset, limit, max_bytes)
    matches = observation.nodes if locator is None else exact_matches(observation.nodes, locator)
    return _page_matches(observation, locator, matches, offset=offset, limit=limit, max_bytes=max_bytes)


def _page_matches(
    observation: Observation, locator: Locator | None, matches: tuple[UINode, ...],
    *, offset: int, limit: int, max_bytes: int,
) -> ObservationPage:
    """Shared bounded page serialization; only validated internal matches."""
    if offset > len(matches):
        raise ToolError("interaction_query_offset", "Offset is beyond the captured matches.")
    page = ObservationPage(
        surface=observation.surface, snapshot_id=observation.snapshot_id, revision=observation.revision,
        locator=locator, offset=offset, total_matches=len(matches), truncated=observation.truncated, nodes=(),
        next_offset=len(matches) if offset < len(matches) else None,
    )
    budget = max_bytes - len(page.model_dump_json().encode())
    nodes: list[UINode] = []
    for node in matches[offset:offset+limit]:
        cost = len(node.model_dump_json().encode()) + 1
        if cost > budget:
            break
        nodes.append(node)
        budget -= cost
    if offset < len(matches) and not nodes:
        raise ToolError("interaction_query_budget", "One matching node cannot fit in the requested byte budget.")
    end = offset + len(nodes)
    page = page.model_copy(update={"nodes": tuple(nodes), "next_offset": end if end < len(matches) else None})
    if len(page.model_dump_json().encode()) > max_bytes:
        raise ToolError("interaction_query_budget", "Query metadata exceeds the byte budget.")
    return page
