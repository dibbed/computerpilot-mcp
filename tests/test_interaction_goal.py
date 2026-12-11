"""Provider boundary: unknown proposals cannot expand a local recipe catalog."""
from __future__ import annotations

import asyncio

import pytest

from core.errors import ToolError
from core.interaction.goal import GoalSpec, HostRecipePlanner, RecipeChoice, compile_goal
from core.interaction.models import Locator, SurfaceRef
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot


def _recipe() -> Recipe:
    target = Locator(role="textbox", identifier="draft")
    return Recipe(recipe_id="fill", version=1, slots=("value",), steps=(RecipeAction(
        surface="page", locator=target, verb="fill", value=Slot(name="value"),
        expected=RecipeExpectation(locator=target, property="value", equals=Slot(name="value")),
    ),))


def _surface(owner: str = "fixture") -> SurfaceRef:
    return SurfaceRef(surface_id="a"*32, owner=owner, epoch="b"*32, kind="browser")


@pytest.mark.parametrize("response", [
    b'{"recipe_id":"other","version":1}',
    b'{"recipe_id":"fill","version":2}',
    b'{"recipe_id":"fill","version":1,"command":"bad"}',
    b'{"recipe_id":"fill","version":"1"}',
    b"not-json",
    b"x"*4097,
])
def test_untrusted_proposal_rejected(response: bytes) -> None:
    class Provider:
        async def propose(self, goal: str, choices: tuple[RecipeChoice, ...]) -> bytes:
            assert choices == (RecipeChoice(recipe_id="fill", version=1),)
            assert "private-value" not in repr(choices)
            return response

    with pytest.raises(ToolError):
        asyncio.run(compile_goal(GoalSpec(goal="run fill v1"), Provider(), [_recipe()], {"value": "private-value"},
                                 "fixture", {"page": _surface()}))


def test_host_planner_compiles_exact_recipe_and_scope() -> None:
    spec = GoalSpec(goal="run fill v1")
    plan = asyncio.run(compile_goal(spec, HostRecipePlanner(), [_recipe()], {"value": "private-value"}, "fixture", {"page": _surface()}))
    assert "private-value" in plan.model_dump_json()
    with pytest.raises(ToolError, match="owner"):
        asyncio.run(compile_goal(spec, HostRecipePlanner(), [_recipe()], {"value": "private-value"},
                                 "fixture", {"page": _surface("other")}))
    with pytest.raises(ToolError, match="authorized"):
        asyncio.run(compile_goal(spec, HostRecipePlanner(), [_recipe()], {"value": "private-value"}, "fixture", {"other": _surface()}))


def test_provider_deadline() -> None:
    class Provider:
        async def propose(self, goal: str, choices: tuple[RecipeChoice, ...]) -> bytes:
            await asyncio.sleep(10)
            return b"{}"

    with pytest.raises(ToolError, match="deadline"):
        asyncio.run(compile_goal(GoalSpec(goal="run fill v1", deadline_sec=.01), Provider(), [_recipe()], {"value": "x"},
                                 "fixture", {"page": _surface()}))
