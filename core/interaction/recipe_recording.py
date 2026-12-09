"""Explicit local recording of verified typed actions, never background input capture."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import SurfaceRef
from core.interaction.recipe import Recipe, RecipeAction, Slot
from core.interaction.recipe_catalog import RecipeCatalog, RecipeScope, Revision
from core.interaction.recipe_runtime import reviewed_scopes
from core.interaction.workflow import AdmittedPlanResult, run_admitted_plan
from core.workflow_store import WorkflowStore


def _slots(action: RecipeAction) -> tuple[str, ...]:
    return tuple(sorted({source.name for source in (action.value, action.expected.equals) if isinstance(source, Slot)}))


class RecipeRecorder:
    """Trusted caller-driven session; stores structural templates only after verification.

    Each recording action still uses the normal live approval and durable
    admission path. A blocked or uncertain attempt closes the entire recording.
    """

    def __init__(
        self, engine: InteractionEngine, store: WorkflowStore, owner: str,
        refs: Mapping[str, SurfaceRef], versions: Mapping[str, str], scopes: Mapping[str, RecipeScope],
        *, deadline_sec: float,
    ) -> None:
        self._engine = engine
        self._store = store
        self._owner = owner
        self._refs = dict(refs)
        self._versions = dict(versions)
        self._scopes = dict(scopes)
        self._budget = deadline_sec
        self._deadline = time.monotonic() + deadline_sec
        self._actions: list[RecipeAction] = []
        self._closed = False
        self._lock = asyncio.Lock()

    @classmethod
    async def start(
        cls, engine: InteractionEngine, store: WorkflowStore, owner: str,
        surfaces: Mapping[str, SurfaceRef], versions: Mapping[str, str],
        *, consent: bool = False, deadline_sec: float = 300.0,
    ) -> RecipeRecorder:
        if consent is not True:
            raise ToolError("interaction_recipe_consent", "Recording requires explicit local consent.")
        if isinstance(deadline_sec, bool) or not 0 < deadline_sec <= 300:
            raise ToolError("interaction_recipe_deadline", "Recording requires a bounded deadline.")
        refs, reviewed = dict(surfaces), dict(versions)
        scopes = await reviewed_scopes(engine, owner, refs, reviewed)
        return cls(engine, store, owner, refs, reviewed, scopes, deadline_sec=deadline_sec)

    def _remaining(self) -> float:
        if self._closed:
            raise ToolError("interaction_recording_closed", "Recording is closed.")
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            self._closed = True
            raise ToolError("interaction_recipe_deadline", "Recording deadline exceeded.")
        return remaining

    async def _check_profiles(self) -> None:
        if await reviewed_scopes(self._engine, self._owner, self._refs, self._versions) != self._scopes:
            raise ToolError("interaction_recipe_scope", "Reviewed recording profile changed.")

    async def record_action(
        self, action: RecipeAction, values: Mapping[str, str],
        *, approve: Callable[[ActionRequest], Awaitable[bool]],
    ) -> AdmittedPlanResult:
        async with self._lock:
            self._remaining()
            if len(self._actions) >= 16:
                raise ToolError("interaction_recording_limit", "Recording is limited to sixteen actions.")
            # Validate the structural template before any effect, including
            # model_copy inputs and literal/slot restrictions from Recipe.
            action = RecipeAction.model_validate_json(action.model_dump_json())
            if action.surface not in self._refs:
                raise ToolError("interaction_recipe_scope", "Action is outside the reviewed recording surfaces.")
            single = Recipe(recipe_id="recording", version=1, slots=_slots(action), steps=(action,),
                            deadline_sec=self._remaining())
            plan = single.bind(values)
            slots = {name for item in (*self._actions, action) for name in _slots(item)}
            if len(slots) > 32:
                raise ToolError("interaction_recording_limit", "Recording is limited to thirty-two slots.")

            async def confirm(request: ActionRequest) -> bool:
                self._remaining()
                await self._check_profiles()
                if await approve(request) is not True:
                    return False
                await self._check_profiles()
                self._remaining()
                return True

            try:
                await self._check_profiles()
                plan = plan.model_copy(update={"deadline_sec": self._remaining()})
                result = await run_admitted_plan(
                    self._store, self._engine, self._owner, plan, self._refs, approve=confirm,
                )
                if result.result.outcome == "verified":
                    self._actions.append(action)
                else:
                    self._closed = True
                return result
            except BaseException:
                # A cancelled or failed effect must never silently become a
                # publishable prefix or authorize a retry.
                self._closed = True
                raise

    def _draft(self, recipe_id: str, version: int) -> Recipe:
        if not self._actions:
            raise ToolError("interaction_recording_empty", "No verified actions were recorded.")
        return Recipe(
            recipe_id=recipe_id, version=version,
            slots=tuple(sorted({name for action in self._actions for name in _slots(action)})),
            steps=tuple(self._actions), deadline_sec=self._budget,
        )

    async def review(self, recipe_id: str, version: int) -> Recipe:
        """Return the structural draft for local review without persisting it."""
        async with self._lock:
            self._remaining()
            await self._check_profiles()
            self._remaining()
            return self._draft(recipe_id, version)

    async def publish(self, catalog: RecipeCatalog, recipe_id: str, version: int, *, consent: bool = False) -> Revision:
        async with self._lock:
            self._remaining()
            if consent is not True:
                raise ToolError("interaction_recipe_consent", "Publishing requires explicit review and consent.")
            if catalog.owner != self._owner:
                raise ToolError("interaction_wrong_owner", "Recording and catalog owners differ.")
            await self._check_profiles()
            self._remaining()
            recipe = self._draft(recipe_id, version)
            scopes = {action.surface: self._scopes[action.surface] for action in self._actions}
            result = catalog.publish(recipe, scopes, consent=True)
            self._closed = True
            return result

    async def discard(self) -> None:
        async with self._lock:
            self._closed = True
            self._actions.clear()
