"""Read-only reusable structural hints. Never store UI values or approvals."""
from __future__ import annotations

import hashlib
import hmac
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from core.config import SETTINGS
from core.errors import ToolError
from core.interaction.models import Contract, Locator, Observation, OwnerId, UINode
from core.interaction_identity import journal_key
from core.memory_store import MEMORY_MAX_BYTES, atomic_save, memory_write_lock
from core.state_paths import unlinked_directory_tree, unlinked_regular_file

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
MAX_HINTS = 256
MAX_TTL_SEC = 30 * 86400
_OWNER = TypeAdapter(OwnerId)


class Hint(Contract):
    scope: Digest
    fingerprint: Digest
    expires_at: Annotated[float, Field(gt=0, allow_inf_nan=False)]


class HintFile(Contract):
    schema_version: Literal[1] = 1
    hints: Annotated[tuple[Hint, ...], Field(max_length=MAX_HINTS)] = ()


class UIMemory:
    """Explicit trusted local opt-in. Scope is a caller-provided app/version fingerprint.

    Only keyed fingerprints are persisted, with TTL and LRU ordering. A hit is
    a suggestion from the supplied fresh observation, not a TargetRef or grant.
    """

    def __init__(self, owner: str, *, enabled: bool = False, root: Path | None = None) -> None:
        self.owner = _OWNER.validate_python(owner, strict=True)
        self.enabled = enabled
        self.root = (root if root is not None else SETTINGS.memory_dir / "ui-hints-v1").absolute()
        self.path = self.root / (hashlib.sha256(self.owner.encode()).hexdigest() + ".json")

    def _check(self) -> None:
        if not self.enabled:
            raise ToolError("interaction_memory_disabled", "UI memory requires explicit local opt-in.")
        if not unlinked_directory_tree(self.root, allow_missing=True):
            raise ToolError("interaction_memory_storage", "Linked memory directory is not supported.")
        self.root.mkdir(parents=True, exist_ok=True)
        if not unlinked_directory_tree(self.root):
            raise ToolError("interaction_memory_storage", "Invalid memory directory identity.")
        if self.path.is_symlink() or (self.path.exists() and not unlinked_regular_file(self.path)):
            raise ToolError("interaction_memory_storage", "Invalid UI memory file identity.")

    def _load(self, now: float) -> list[Hint]:
        if not self.path.exists():
            return []
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MEMORY_MAX_BYTES + 1)
            if len(raw) > MEMORY_MAX_BYTES:
                raise ValueError("Oversized UI memory")
            data = HintFile.model_validate_json(raw)
        except (OSError, ValueError):
            raise ToolError("interaction_memory_storage", "UI memory is invalid.") from None
        return [hint for hint in data.hints if hint.expires_at > now]

    def _save(self, hints: list[Hint]) -> None:
        atomic_save(self.path, HintFile(hints=tuple(hints)).model_dump(mode="json"))

    @staticmethod
    def _hash(key: bytes, domain: str, value: str) -> str:
        return hmac.new(key, (domain + "\0" + value).encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _locator(node: UINode) -> Locator | None:
        if not node.identifier or not node.role or node.sensitive or not node.enabled or not node.visible or node.provenance == "vision":
            return None
        return Locator(role=node.role, identifier=node.identifier, frame=node.frame if node.provenance == "dom" else None,
                       ancestors=node.ancestors or None)

    def _check_observation(self, observation: Observation, app_version: str) -> None:
        if observation.surface.owner != self.owner:
            raise ToolError("interaction_wrong_owner", "UI memory observation owner differs.")
        if observation.truncated or not 1 <= len(app_version) <= 256:
            raise ToolError("interaction_memory_scope", "Complete observation and bounded app/version scope required.")

    def remember(
        self, observation: Observation, node_ref: str, *, app_version: str, ttl_sec: int = 86400,
    ) -> None:
        self._check_observation(observation, app_version)
        if type(ttl_sec) is not int or not 1 <= ttl_sec <= MAX_TTL_SEC:
            raise ToolError("interaction_memory_ttl", "TTL outside the supported bound.")
        nodes = [node for node in observation.nodes if node.ref == node_ref]
        locator = self._locator(nodes[0]) if len(nodes) == 1 else None
        if locator is None or sum(locator.matches(node) for node in observation.nodes) != 1:
            raise ToolError("interaction_memory_scope", "A unique visible non-sensitive structural locator is required.")
        self._check()
        with memory_write_lock(self.path):
            self._check()
            now = time.time()
            hints = self._load(now)
            key = journal_key(self.path, create=not self.path.exists())
            scope = self._hash(key, "scope", observation.surface.kind + "\0" + app_version)
            fingerprint = self._hash(key, "locator", locator.model_dump_json())
            hints = [hint for hint in hints if (hint.scope, hint.fingerprint) != (scope, fingerprint)]
            self._save([*hints, Hint(scope=scope, fingerprint=fingerprint, expires_at=now + ttl_sec)][-MAX_HINTS:])

    def suggest(self, observation: Observation, *, app_version: str) -> tuple[Locator, ...]:
        self._check_observation(observation, app_version)
        self._check()
        with memory_write_lock(self.path):
            self._check()
            if not self.path.exists():
                return ()
            hints = self._load(time.time())
            key = journal_key(self.path, create=False)
            scope = self._hash(key, "scope", observation.surface.kind + "\0" + app_version)
            candidates: dict[str, Locator] = {}
            duplicates: set[str] = set()
            for node in observation.nodes:
                locator = self._locator(node)
                if locator is not None:
                    fp = self._hash(key, "locator", locator.model_dump_json())
                    if fp in candidates:
                        duplicates.add(fp)
                    candidates[fp] = locator
            hits = [hint for hint in hints if hint.scope == scope and hint.fingerprint in candidates
                    and hint.fingerprint not in duplicates
                    and sum(candidates[hint.fingerprint].matches(n) for n in observation.nodes) == 1]
            self._save([hint for hint in hints if hint not in hits] + hits)
            return tuple(candidates[hint.fingerprint] for hint in hits)

    def export(self) -> HintFile:
        self._check()
        with memory_write_lock(self.path):
            self._check()
            hints = self._load(time.time())
            if self.path.exists():
                self._save(hints)
            return HintFile(hints=tuple(hints))

    def delete(self) -> None:
        self._check()
        with memory_write_lock(self.path):
            self._check()
            self.path.unlink(missing_ok=True)
            self.path.with_name(self.path.name + ".interaction-key").unlink(missing_ok=True)
