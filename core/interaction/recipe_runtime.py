"""Trusted local catalog-to-engine bridge, never an MCP approval endpoint."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Mapping

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import SurfaceRef
from core.interaction.recipe_catalog import RecipeCatalog, RecipeScope
from core.interaction.workflow import AdmittedPlanResult, run_admitted_plan
from core.workflow_store import WorkflowStore


async def reviewed_scopes(
    engine: InteractionEngine, owner: str, surfaces: Mapping[str, SurfaceRef], versions: Mapping[str, str],
) -> dict[str, RecipeScope]:
    """Combine live native identity with explicitly reviewed app/schema versions."""
    if set(surfaces) != set(versions) or not 1 <= len(surfaces) <= 16 or any(ref.owner != owner for ref in surfaces.values()):
        raise ToolError("interaction_recipe_scope", "Exact owner-bound reviewed surface mapping is required.")
    return {alias: RecipeScope(kind=ref.kind, identity=await engine.profile_identity(owner, ref),
                               app_version=versions[alias]) for alias, ref in surfaces.items()}


async def run_saved_recipe(
    catalog: RecipeCatalog, store: WorkflowStore, engine: InteractionEngine, recipe_id: str, version: int,
    values: Mapping[str, str], surfaces: Mapping[str, SurfaceRef], versions: Mapping[str, str],
    *, approve: Callable[[ActionRequest], Awaitable[bool]],
) -> AdmittedPlanResult:
    started = time.monotonic()
    refs, reviewed = dict(surfaces), dict(versions)
    scopes = await reviewed_scopes(engine, catalog.owner, refs, reviewed)
    recipe = catalog.resolve(recipe_id, version, scopes)
    plan = recipe.bind(values)

    async def confirm(request: ActionRequest) -> bool:
        # Revocation and live profile are checked before and after the
        # operator's exact approval. In-flight effects cannot be revoked
        # retroactively; catalog storage does not grant native authority.
        current = await reviewed_scopes(engine, catalog.owner, refs, reviewed)
        if catalog.resolve(recipe_id, version, current) != recipe:
            return False
        if await approve(request) is not True:
            return False
        current = await reviewed_scopes(engine, catalog.owner, refs, reviewed)
        return catalog.resolve(recipe_id, version, current) == recipe

    remaining = plan.deadline_sec - (time.monotonic() - started)
    if remaining <= 0:
        raise ToolError("interaction_plan_deadline", "Recipe profile review exceeded the plan deadline.")
    return await run_admitted_plan(store, engine, catalog.owner, plan.model_copy(update={"deadline_sec": remaining}), refs, approve=confirm)
