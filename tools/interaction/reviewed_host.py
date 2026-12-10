"""Explicit local operator host for the existing authenticated MCP runtime.

No automatic approval, remote profile mutation, generic desktop acquisition,
or second scheduler. A console is required for actual operator decisions.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError, model_validator

from core.client_auth import _read_policy_file, _unique_keys
from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.app_profiles import ProfileSurface, ReviewedAppProfile, ReviewedGoalBinding
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import HostProgramPlanner, ProgramPlanner
from core.interaction.model_provider import LocalModelProgramPlanner
from core.interaction.models import Contract, DesktopLaunch, ExplorerAttach, OwnerId, SurfaceRef, UINode
from core.interaction.plan import ActionStep, Alias, LiteralText, TextSource

Review = Callable[[str, dict[str, Any]], Awaitable[bool]]


class DesktopProfile(Contract):
    owner: OwnerId
    profile: Alias
    request: DesktopLaunch | ExplorerAttach


class LocalPlannerConfig(Contract):
    port: Annotated[int, Field(ge=1, le=65535)]
    model: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:/-]{1,128}$")]
    consent: Literal[True]


class GoalProfile(Contract):
    owner: OwnerId
    profile: ReviewedAppProfile
    model: LocalPlannerConfig | None = None


class ReviewedHostCatalog(Contract):
    schema_version: Literal[1] = 1
    desktops: Annotated[tuple[DesktopProfile, ...], Field(max_length=64)] = ()
    goals: Annotated[tuple[GoalProfile, ...], Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def unique_profiles(self) -> ReviewedHostCatalog:
        desktops = {(entry.owner, entry.profile) for entry in self.desktops}
        goals = {(entry.owner, entry.profile.profile_id) for entry in self.goals}
        if len(desktops) != len(self.desktops) or len(goals) != len(self.goals):
            raise ValueError("Duplicate owner/profile bindings")
        return self

    @classmethod
    def load(cls, path: Path) -> ReviewedHostCatalog:
        try:
            raw = _read_policy_file(path)
            if len(raw) > 65536:
                raise ValueError("Profile catalog exceeds the trusted configuration limit")
            parsed = json.loads(raw, object_pairs_hook=_unique_keys)
            return cls.model_validate_json(json.dumps(parsed, ensure_ascii=False))
        except (OSError, ValueError, TypeError, RecursionError, ValidationError):
            raise ValueError("Invalid reviewed interaction host catalog.") from None


class ConsoleReview:
    """Bounded local TTY challenge; no abandoned blocking input threads."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()

    async def __call__(self, kind: str, payload: dict[str, Any]) -> bool:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            return False
        async with self.lock:
            nonce = secrets.token_hex(6)
            # Escaped local-only details, not a persisted log or model prompt.
            print(json.dumps({"review": kind, "request": payload}, ensure_ascii=True), file=sys.stderr, flush=True)
            print(f"Type {nonce} and Enter to approve this exact request within 25 seconds:", file=sys.stderr, flush=True)
            deadline = time.monotonic() + 25
            if sys.platform == "win32":
                import msvcrt

                entered = ""
                while time.monotonic() < deadline:
                    if not msvcrt.kbhit():
                        await asyncio.sleep(.05)
                        continue
                    char = msvcrt.getwch()
                    if char in ("\r", "\n"):
                        return secrets.compare_digest(entered, nonce)
                    if char == "\b":
                        entered = entered[:-1]
                    elif char in "0123456789abcdef" and len(entered) < len(nonce):
                        entered += char
                    else:
                        return False
                return False
            import select

            while time.monotonic() < deadline:
                if select.select([sys.stdin], [], [], 0)[0]:
                    return secrets.compare_digest(sys.stdin.readline(64).strip(), nonce)
                await asyncio.sleep(.05)
            return False


def _text_matches(source: TextSource | None, value: str | None) -> bool:
    if source is None:
        return value is None
    if isinstance(source, LiteralText):
        return value == source.text
    return value is not None


def _matches(step: ActionStep, node: UINode, request: ActionRequest) -> bool:
    return (
        step.verb == request.verb and step.locator.matches(node)
        and step.expected.locator == request.expected.locator and step.expected.property == request.expected.property
        and _text_matches(step.value, request.value) and _text_matches(step.expected.equals, request.expected.equals)
        and (step.expected.equals != step.value or request.expected.equals == request.value)
        and request.timeout_sec <= step.timeout_sec
    )


class ReviewedHost:
    def __init__(self, catalog: ReviewedHostCatalog, review: Review, get_engine: Callable[[], InteractionEngine | None]) -> None:
        self.catalog = ReviewedHostCatalog.model_validate_json(catalog.model_dump_json())
        self.review, self.get_engine = review, get_engine
        self.engine: InteractionEngine | None = None
        self.bound: dict[SurfaceRef, tuple[ReviewedGoalBinding, dict[str, SurfaceRef]]] = {}
        self.lock = asyncio.Lock()

    def _engine(self) -> InteractionEngine:
        engine = self.get_engine()
        if engine is None:
            raise ToolError("interaction_unavailable", "Reviewed host runtime is not ready.")
        if engine is not self.engine:
            self.bound.clear()
            self.engine = engine
        return engine

    async def desktop(self, owner: str, profile: str) -> DesktopLaunch | ExplorerAttach | None:
        self._engine()
        entry = next((item for item in self.catalog.desktops if (item.owner, item.profile) == (owner, profile)), None)
        if entry is None:
            return None
        if await self.review("desktop_acquisition", entry.model_dump(mode="json")) is not True:
            return None
        return entry.request

    async def goal(
        self, owner: str, profile: str, goal: GoalSpec, surfaces: Mapping[str, SurfaceRef],
    ) -> ReviewedGoalBinding | None:
        engine = self._engine()
        entry = next((item for item in self.catalog.goals if (item.owner, item.profile.profile_id) == (owner, profile)), None)
        if entry is None:
            return None
        refs = dict(surfaces)
        if set(refs) != {item.alias for item in entry.profile.surfaces} or any(ref.owner != owner for ref in refs.values()):
            return None
        async with self.lock:
            # Drop the entire reviewed group if any of its exact live refs
            # closed. A new review never revives or rebinds an old group.
            self.bound = {ref: admitted for ref, admitted in self.bound.items()
                          if all(engine.has_live_surface(item) for item in admitted[1].values())}
            if len(set(self.bound) | set(refs.values())) > 64:
                raise ToolError("interaction_profile_capacity", "Reviewed host surface capacity is reached.")
            if any(ref in self.bound and (self.bound[ref][0].profile != entry.profile or self.bound[ref][1] != refs)
                   for ref in refs.values()):
                return None
            if await self.review("goal_catalog", {"owner": owner, "goal": goal.model_dump(mode="json"),
                                  "profile": entry.profile.model_dump(mode="json"),
                                  "surfaces": {alias: ref.model_dump(mode="json") for alias, ref in refs.items()}}) is not True:
                return None
            if self._engine() is not engine:
                return None

            async def guard(received_owner: str, ref: SurfaceRef, item: ProfileSurface) -> bool:
                return (
                    self._engine() is engine and received_owner == owner and refs.get(item.alias) == ref
                    and item in entry.profile.surfaces
                )

            planner: ProgramPlanner = HostProgramPlanner()
            if entry.model is not None:
                planner = LocalModelProgramPlanner(port=entry.model.port, model=entry.model.model, consent=entry.model.consent)
            binding = ReviewedGoalBinding(entry.profile, planner, guard)
            # Check live fingerprint and markers before admitting the catalog.
            await binding.require_all(engine, owner, refs)
            for ref in refs.values():
                self.bound[ref] = (binding, refs)
            return binding

    async def approve(self, owner: str, request: ActionRequest) -> bool:
        engine = self._engine()
        ref = request.target.surface
        admitted = self.bound.get(ref)
        if admitted is None or ref.owner != owner:
            return False
        binding, refs = admitted
        await binding.require_scope(engine, owner, refs, ref)
        node = await engine.review_prepared_action(owner, request)
        aliases = {alias for alias, surface in refs.items() if surface == ref}
        choices = [op for op in binding.profile.program.operations
                   if isinstance(op.step, ActionStep) and op.step.surface in aliases and _matches(op.step, node, request)]
        if len(choices) != 1:
            return False
        decision = await self.review("exact_action", {"owner": owner, "operation": choices[0].operation,
                                     "target": node.model_dump(mode="json"), "request": request.model_dump(mode="json")})
        if decision is not True or self._engine() is not engine or self.bound.get(ref) != admitted:
            return False
        await binding.require_scope(engine, owner, refs, ref)
        return await engine.review_prepared_action(owner, request) == node
