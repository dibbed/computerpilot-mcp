"""UI hints and immutable recipe contracts: no persistent input data or grants."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.memory import UIMemory
from core.interaction.models import Locator, Observation, SurfaceRef, UINode
from core.interaction.plan import LiteralText
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot


def observation(owner: str = "alice", *, duplicate: bool = False, sensitive: bool = False) -> Observation:
    node = UINode(ref="n1", role="button", identifier="fixture-private-id", name="fixture-private-name",
                  text="fixture-private-content", provenance="dom", sensitive=sensitive)
    return Observation(
        surface=SurfaceRef(surface_id="a"*32, owner=owner, epoch="b"*32, kind="browser"),
        snapshot_id="c"*32, revision=1, truncated=False,
        nodes=(node, node.model_copy(update={"ref": "n2", "sensitive": True})) if duplicate else (node,),
    )


def test_opt_in_owner_scope_ttl_redaction_and_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "hints"
    with pytest.raises(ToolError, match="opt-in"):
        UIMemory("alice", root=root).remember(observation(), "n1", app_version="fixture:1")
    assert not root.exists()
    memory = UIMemory("alice", enabled=True, root=root)
    with pytest.raises(ToolError, match="owner"):
        memory.remember(observation("bob"), "n1", app_version="fixture:1")
    with pytest.raises(ToolError, match="unique"):
        memory.remember(observation(duplicate=True), "n1", app_version="fixture:1")
    with pytest.raises(ToolError, match="unique"):
        memory.remember(observation(sensitive=True), "n1", app_version="fixture:1")
    now = time.time()
    monkeypatch.setattr("core.interaction.memory.time.time", lambda: now)
    memory.remember(observation(), "n1", app_version="fixture:1", ttl_sec=10)
    stored = memory.path.read_text(encoding="utf-8")
    assert "fixture-private" not in stored and "fixture:1" not in stored
    reopened = UIMemory("alice", enabled=True, root=root)
    assert reopened.suggest(observation(), app_version="fixture:1") == (
        Locator(role="button", identifier="fixture-private-id", frame=""),
    )
    assert reopened.suggest(observation(), app_version="fixture:2") == ()
    assert reopened.suggest(observation(duplicate=True), app_version="fixture:1") == ()
    assert reopened.suggest(observation(sensitive=True), app_version="fixture:1") == ()
    assert not UIMemory("bob", enabled=True, root=root).export().hints
    assert len(reopened.export().hints) == 1
    now += 11
    assert reopened.suggest(observation(), app_version="fixture:1") == ()
    assert not reopened.export().hints
    reopened.delete()
    assert not reopened.path.exists()
    assert not reopened.path.with_name(reopened.path.name + ".interaction-key").exists()


def test_recipe_slots_and_dry_run() -> None:
    locator = Locator(role="textbox", identifier="draft")
    step = RecipeAction(surface="page", locator=locator, verb="fill", value=Slot(name="data"),
                        expected=RecipeExpectation(locator=locator, property="value", equals=Slot(name="data")))
    recipe = Recipe(recipe_id="fill-draft", version=1, slots=("data",), steps=(step,))
    assert recipe.dry_run()["approval_required"] is True
    assert recipe.dry_run()["live_targets_verified"] is False
    plan = recipe.bind({"data": "runtime-private-value"})
    assert "runtime-private-value" in plan.model_dump_json()
    assert "runtime-private-value" not in recipe.model_dump_json()
    assert Recipe.model_validate_json(recipe.model_dump_json()) == recipe
    with pytest.raises(ToolError):
        recipe.bind({})
    with pytest.raises(ValidationError):
        Recipe(recipe_id="bad", version=1, steps=(step,))
    with pytest.raises(ValidationError):
        Recipe(recipe_id="bad", version=1, slots=("data",), steps=(step.model_copy(update={"value": LiteralText(text="private")}),))
    with pytest.raises(ValidationError):
        Recipe(recipe_id="bad", version=1, slots=("data",), steps=(step.model_copy(update={"locator": Locator(name="private")}),))

def test_desktop_memory_does_not_emit_browser_frame_filter(tmp_path: Path) -> None:
    original = observation()
    desktop = original.model_copy(update={
        "surface": original.surface.model_copy(update={"kind": "desktop"}),
        "nodes": (original.nodes[0].model_copy(update={"provenance": "uia"}),),
    })
    memory = UIMemory("alice", enabled=True, root=tmp_path)
    memory.remember(desktop, "n1", app_version="fixture:1")
    assert memory.suggest(desktop, app_version="fixture:1") == (
        Locator(role="button", identifier="fixture-private-id"),
    )
