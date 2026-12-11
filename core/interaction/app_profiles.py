"""Versioned host-reviewed app programs. A profile is not an approval grant."""
from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.errors import ToolError
from core.interaction.actions import Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import GoalProgram, ProgramPlanner
from core.interaction.models import Contract, Locator, SurfaceRef
from core.interaction.plan import ActionStep, Alias, LiteralText
from core.interaction.recipe_catalog import RecipeScope

AppFamily = Literal["generic", "chromium", "edge", "notepad", "explorer", "vscode", "telegram"]


class ProfileSurface(Contract):
    alias: Alias
    family: AppFamily
    scope: RecipeScope
    context: Annotated[tuple[Expectation, ...], Field(max_length=8)] = ()

    @model_validator(mode="after")
    def check_kind(self) -> ProfileSurface:
        if self.family in {"chromium", "edge"} and self.scope.kind != "browser":
            raise ValueError("Browser profile requires a browser scope")
        if self.family in {"notepad", "explorer", "vscode", "telegram"} and self.scope.kind != "desktop":
            raise ValueError("Desktop application profile requires a desktop scope")
        if self.family in {"telegram", "explorer"} and not self.context:
            raise ValueError("External application profile requires reviewed context markers")
        for marker in self.context:
            if (
                not _structural(marker.locator)
                or marker.locator.role not in {"text", "button", "heading", "window", "listitem"}
                or marker.property not in {"name", "text"}
            ):
                raise ValueError("Context marker requires a structural public name or text predicate")
        return self


def _structural(locator: Locator) -> bool:
    return bool(locator.identifier and locator.role and locator.name is None and locator.text is None and locator.label is None)


class ReviewedAppProfile(Contract):
    schema_version: Literal[1] = 1
    profile_id: Alias
    revision: Annotated[int, Field(ge=1)]
    surfaces: Annotated[tuple[ProfileSurface, ...], Field(min_length=1, max_length=16)]
    program: GoalProgram

    @model_validator(mode="after")
    def check_program(self) -> ReviewedAppProfile:
        scopes = {surface.alias: surface for surface in self.surfaces}
        if len(scopes) != len(self.surfaces) or set(scopes) != {op.step.surface for op in self.program.operations}:
            raise ValueError("Profile must bind exactly the catalog surface aliases")
        for op in self.program.operations:
            family = scopes[op.step.surface].family
            step = op.step
            if not isinstance(step, ActionStep):
                continue
            if family == "explorer":
                raise ValueError("Explorer profile is read-only in this initial scoped implementation")
            if family != "telegram":
                continue
            # A reviewed test-account profile may navigate to settings or edit
            # the exact draft control; never send, submit, press, or invoke a
            # caller-selected chat/action. No automatic account discovery.
            if not _structural(step.locator) or not _structural(step.expected.locator):
                raise ValueError("Telegram operations require reviewed structural locators")
            if op.operation == "open_settings":
                if step.verb != "click" or step.locator.role != "button" or step.expected.property not in {"name", "text"}:
                    raise ValueError("Telegram settings operation must be a reviewed navigation effect")
            elif op.operation in {"fill_draft", "clear_draft"}:
                if (
                    step.verb != ("fill" if op.operation == "fill_draft" else "clear")
                    or step.locator.role != "textbox" or step.expected.locator != step.locator
                    or step.expected.property != "value"
                    or (op.operation == "fill_draft" and step.expected.equals != step.value)
                    or (op.operation == "clear_draft" and step.expected.equals != LiteralText(text=""))
                ):
                    raise ValueError("Telegram draft operation must verify the exact local draft value")
            else:
                raise ValueError("Telegram profile admits no other mutation operations")
        return self

    def digest(self) -> str:
        # The digest is included inside the existing authenticated task binding;
        # neither catalog data nor raw values are persisted to its ledger.
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()


# Host must independently establish active account/chat, test folder, or
# other contextual scope. A matching executable fingerprint alone is not enough.
ProfileGuard = Callable[[str, SurfaceRef, ProfileSurface], Awaitable[bool]]


@dataclass(frozen=True)
class ReviewedGoalBinding:
    profile: ReviewedAppProfile
    planner: ProgramPlanner
    guard: ProfileGuard

    def validated(self) -> ReviewedGoalBinding:
        return ReviewedGoalBinding(
            ReviewedAppProfile.model_validate_json(self.profile.model_dump_json()), self.planner, self.guard,
        )

    async def require_scope(
        self, engine: InteractionEngine, owner: str, surfaces: Mapping[str, SurfaceRef], ref: SurfaceRef,
    ) -> None:
        matches = [item for item in self.profile.surfaces if surfaces.get(item.alias) == ref]
        if len(matches) != 1 or ref.owner != owner or matches[0].scope.kind != ref.kind:
            raise ToolError("interaction_profile_scope", "Reviewed profile does not bind this exact surface.")
        item = matches[0]
        if await engine.profile_identity(owner, ref) != item.scope.identity:
            raise ToolError("interaction_profile_changed", "Live application fingerprint differs from the reviewed profile.")
        for marker in item.context:
            if not await engine.check_profile_context(owner, ref, marker):
                raise ToolError("interaction_profile_scope", "Reviewed context marker is no longer present.")
        if await self.guard(owner, ref, item) is not True:
            raise ToolError("interaction_profile_scope", "Trusted context guard did not confirm the reviewed application scope.")

    async def require_all(self, engine: InteractionEngine, owner: str, surfaces: Mapping[str, SurfaceRef]) -> None:
        if set(surfaces) != {item.alias for item in self.profile.surfaces} or len(set(surfaces.values())) != len(surfaces):
            raise ToolError("interaction_profile_scope", "Reviewed goal requires distinct exact surface aliases.")
        for ref in surfaces.values():
            await self.require_scope(engine, owner, surfaces, ref)


HostGoal = Callable[[str, str, GoalSpec, Mapping[str, SurfaceRef]], Awaitable[ReviewedGoalBinding | None]]
