"""Persistent recipe lifecycle: opt-in, exact scope, revocation and integrity."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.errors import ToolError
from core.interaction.models import Locator
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot
from core.interaction.recipe_catalog import RecipeCatalog, RecipeScope


def recipe(version: int = 1, identifier: str = "fixture-draft") -> Recipe:
    target = Locator(role="textbox", identifier=identifier)
    return Recipe(recipe_id="fill", version=version, slots=("value",), steps=(RecipeAction(
        surface="page", locator=target, verb="fill", value=Slot(name="value"),
        expected=RecipeExpectation(locator=target, property="value", equals=Slot(name="value")),
    ),))


def scopes(version: str = "review-1") -> dict[str, RecipeScope]:
    return {"page": RecipeScope(kind="browser", identity="a"*64, app_version=version)}


def test_persistent_revisions_and_consent(tmp_path: Path) -> None:
    root = tmp_path / "recipes"
    with pytest.raises(ToolError, match="opt-in"):
        RecipeCatalog("alice", root=root).publish(recipe(), scopes(), consent=True)
    assert not root.exists()
    c = RecipeCatalog("alice", root=root, enabled=True)
    with pytest.raises(ToolError, match="consent"):
        c.publish(recipe(), scopes())
    assert not root.exists()
    first = c.publish(recipe(), scopes(), consent=True)
    assert first == c.publish(recipe(), scopes(), consent=True)
    reopened = RecipeCatalog("alice", root=root, enabled=True)
    restored = reopened.resolve("fill", 1, scopes())
    assert restored == recipe()
    assert "private runtime" in restored.bind({"value": "private runtime"}).model_dump_json()
    assert "private runtime" not in c.path.read_text(encoding="utf-8")
    assert "review-1" not in c.path.read_text(encoding="utf-8")
    with pytest.raises(ToolError, match="changed"):
        reopened.resolve("fill", 1, scopes("review-2"))
    with pytest.raises(ToolError, match="immutable"):
        reopened.publish(recipe(identifier="different"), scopes(), consent=True)
    reopened.publish(recipe(2), scopes("review-2"), consent=True)
    assert not RecipeCatalog("bob", root=root, enabled=True).export().revisions
    with pytest.raises(ToolError, match="consent"):
        reopened.revoke("fill", 1)
    assert reopened.revoke("fill", 1, consent=True)
    assert not reopened.revoke("fill", 1, consent=True)
    with pytest.raises(ToolError, match="revoked"):
        reopened.resolve("fill", 1, scopes())
    with pytest.raises(ToolError, match="immutable"):
        reopened.publish(recipe(), scopes(), consent=True)
    assert reopened.resolve("fill", 2, scopes("review-2")) == recipe(2)
    reopened.delete_all(consent=True)
    assert not reopened.path.exists()
    assert not reopened.path.with_name(reopened.path.name + ".interaction-key").exists()


def test_catalog_tampering_and_key_loss_fail_closed(tmp_path: Path) -> None:
    c = RecipeCatalog("alice", root=tmp_path, enabled=True)
    c.publish(recipe(), scopes(), consent=True)
    original = c.path.read_text(encoding="utf-8")
    raw = json.loads(original)
    raw["catalog"]["revisions"][0]["recipe"]["deadline_sec"] = 20.0
    c.path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ToolError, match="unauthenticated"):
        c.resolve("fill", 1, scopes())
    c.path.write_text(original, encoding="utf-8")
    c.path.with_name(c.path.name + ".interaction-key").unlink()
    with pytest.raises(ToolError, match="identity key"):
        c.resolve("fill", 1, scopes())
    with pytest.raises(ToolError, match="identity key"):
        c.publish(recipe(2), scopes(), consent=True)
