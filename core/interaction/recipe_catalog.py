"""Opt-in immutable local recipe revisions using existing compact memory storage.

The stored catalog is advisory, never execution authority. App/schema versions
are reviewed by a trusted local caller; the live native identity is checked
separately. Runtime slot values, approvals, screenshots and UI text are absent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from core.config import SETTINGS
from core.errors import ToolError
from core.interaction.models import Contract, OwnerId, SurfaceKind
from core.interaction.plan import Alias
from core.interaction.recipe import Recipe
from core.interaction_identity import journal_key
from core.memory_store import MEMORY_MAX_BYTES, atomic_save, memory_write_lock
from core.state_paths import unlinked_directory_tree, unlinked_regular_file

MAX_REVISIONS = 64
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[int, Field(ge=1)]
_OWNER = TypeAdapter(OwnerId)


class RecipeScope(Contract):
    kind: SurfaceKind
    identity: Digest
    app_version: Annotated[str, Field(min_length=1, max_length=256)]


class Revision(Contract):
    recipe_id: Alias
    version: Version
    scope_digest: Digest
    recipe: Recipe | None

    @model_validator(mode="after")
    def check_identity(self) -> Revision:
        if self.recipe is not None and (self.recipe.recipe_id, self.recipe.version) != (self.recipe_id, self.version):
            raise ValueError("Recipe identity mismatch")
        return self


class Catalog(Contract):
    schema_version: Literal[1] = 1
    revisions: Annotated[tuple[Revision, ...], Field(max_length=MAX_REVISIONS)] = ()

    @model_validator(mode="after")
    def unique(self) -> Catalog:
        ids = {(r.recipe_id, r.version) for r in self.revisions}
        if len(ids) != len(self.revisions):
            raise ValueError("Duplicate recipe revision")
        return self


class Envelope(Contract):
    catalog: Catalog
    mac: Digest


def _canonical(model: Contract) -> bytes:
    return json.dumps(model.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


class RecipeCatalog:
    def __init__(self, owner: str, *, enabled: bool = False, root: Path | None = None) -> None:
        self.owner = _OWNER.validate_python(owner, strict=True)
        self.enabled = enabled
        self.root = (root if root is not None else SETTINGS.memory_dir / "ui-recipes-v1").absolute()
        self.path = self.root / (hashlib.sha256(self.owner.encode()).hexdigest() + ".json")

    def _check(self) -> None:
        if not self.enabled:
            raise ToolError("interaction_recipe_disabled", "Recipe storage requires explicit local opt-in.")
        if not unlinked_directory_tree(self.root, allow_missing=True):
            raise ToolError("interaction_recipe_storage", "Linked recipe directory is not supported.")
        self.root.mkdir(parents=True, exist_ok=True)
        if not unlinked_directory_tree(self.root) or self.path.is_symlink() or (
            self.path.exists() and not unlinked_regular_file(self.path)
        ):
            raise ToolError("interaction_recipe_storage", "Invalid recipe storage identity.")

    def _mac(self, key: bytes, domain: bytes, value: bytes) -> str:
        return hmac.new(key, domain + b"\0" + self.owner.encode() + b"\0" + value, hashlib.sha256).hexdigest()

    def _scope_digest(self, key: bytes, recipe: Recipe, scopes: Mapping[str, RecipeScope]) -> str:
        required = {step.surface for step in recipe.steps}
        if set(scopes) != required or len(required) > 16:
            raise ToolError("interaction_recipe_scope", "Provide exactly the reviewed application scopes.")
        canonical = json.dumps({a: s.model_dump(mode="json") for a, s in scopes.items()},
                               sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        return self._mac(key, b"recipe-scope-v1", canonical)

    def _load(self) -> tuple[Catalog, bytes | None]:
        if not self.path.exists():
            return Catalog(), None
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MEMORY_MAX_BYTES + 1)
            if len(raw) > MEMORY_MAX_BYTES:
                raise ValueError("Oversized catalog")
            envelope = Envelope.model_validate_json(raw)
            key = journal_key(self.path, create=False)
            if not hmac.compare_digest(envelope.mac, self._mac(key, b"recipe-catalog-v1", _canonical(envelope.catalog))):
                raise ValueError("Invalid catalog integrity")
        except (OSError, ValueError):
            raise ToolError("interaction_recipe_storage", "Recipe catalog is invalid or unauthenticated.") from None
        return envelope.catalog, key

    def _save(self, data: Catalog, key: bytes) -> None:
        envelope = Envelope(catalog=data, mac=self._mac(key, b"recipe-catalog-v1", _canonical(data)))
        atomic_save(self.path, envelope.model_dump(mode="json"))

    def publish(self, recipe: Recipe, scopes: Mapping[str, RecipeScope], *, consent: bool = False) -> Revision:
        if consent is not True:
            raise ToolError("interaction_recipe_consent", "Publishing a reviewed recipe requires explicit consent.")
        # model_copy can bypass Pydantic validators, so revalidate at storage boundary.
        recipe = Recipe.model_validate_json(recipe.model_dump_json())
        self._check()
        with memory_write_lock(self.path):
            self._check()
            data, key = self._load()
            key = key if key is not None else journal_key(self.path, create=True)
            revision = Revision(recipe_id=recipe.recipe_id, version=recipe.version, recipe=recipe,
                                scope_digest=self._scope_digest(key, recipe, scopes))
            previous = [r for r in data.revisions if r.recipe_id == recipe.recipe_id]
            existing = next((r for r in previous if r.version == recipe.version), None)
            if existing is not None:
                if existing == revision:
                    return existing
                raise ToolError("interaction_recipe_conflict", "Recipe revisions are immutable, including revoked revisions.")
            if previous and recipe.version <= max(r.version for r in previous):
                raise ToolError("interaction_recipe_conflict", "New revisions must increase the version.")
            if len(data.revisions) >= MAX_REVISIONS:
                raise ToolError("interaction_recipe_capacity", "Recipe catalog capacity reached; no automatic revision eviction.")
            self._save(Catalog(revisions=(*data.revisions, revision)), key)
            return revision

    def resolve(self, recipe_id: str, version: int, scopes: Mapping[str, RecipeScope]) -> Recipe:
        self._check()
        with memory_write_lock(self.path):
            self._check()
            data, key = self._load()
            item = next((r for r in data.revisions if r.recipe_id == recipe_id and r.version == version), None)
            if item is None or item.recipe is None or key is None:
                raise ToolError("interaction_recipe_not_found", "Recipe revision is missing or revoked.")
            if not hmac.compare_digest(item.scope_digest, self._scope_digest(key, item.recipe, scopes)):
                raise ToolError("interaction_recipe_scope", "Application identity or reviewed version changed.")
            return item.recipe

    def export(self) -> Catalog:
        self._check()
        with memory_write_lock(self.path):
            self._check()
            return self._load()[0]

    def revoke(self, recipe_id: str, version: int, *, consent: bool = False) -> bool:
        if consent is not True:
            raise ToolError("interaction_recipe_consent", "Revoking a recipe requires explicit consent.")
        self._check()
        with memory_write_lock(self.path):
            self._check()
            data, key = self._load()
            item = next((r for r in data.revisions if r.recipe_id == recipe_id and r.version == version), None)
            if item is None or item.recipe is None or key is None:
                return False
            # Remove the recipe body but preserve immutable revision identity.
            self._save(Catalog(revisions=tuple(r.model_copy(update={"recipe": None}) if r == item else r for r in data.revisions)), key)
            return True

    def delete_all(self, *, consent: bool = False) -> None:
        if consent is not True:
            raise ToolError("interaction_recipe_consent", "Deleting the recipe catalog requires explicit consent.")
        self._check()
        with memory_write_lock(self.path):
            self._check()
            self.path.unlink(missing_ok=True)
            self.path.with_name(self.path.name + ".interaction-key").unlink(missing_ok=True)
