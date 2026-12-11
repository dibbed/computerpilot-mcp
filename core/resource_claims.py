"""Durable resource-claim models and process-local execution capability context."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

import psutil

from core.resource_locks import canonical_path
from core.windows_job import NativeOwnershipRequiredError

if TYPE_CHECKING:
    from core.process_ownership import OwnedProcess
    from core.workflow_store import WorkflowStore

ClaimMode = Literal["read", "write"]
ClaimScope = Literal["exact", "subtree"]


@dataclass(frozen=True, slots=True, order=True)
class ResourceClaim:
    kind: str
    key: str
    mode: ClaimMode
    scope: ClaimScope = "exact"

    def __post_init__(self) -> None:
        if not self.kind or len(self.kind) > 40:
            raise ValueError("resource claim kind must contain 1..40 characters")
        if not self.key or len(self.key) > 4_000:
            raise ValueError("resource claim key must contain 1..4000 characters")
        if self.mode not in {"read", "write"}:
            raise ValueError("resource claim mode must be read or write")
        if self.scope not in {"exact", "subtree"}:
            raise ValueError("resource claim scope must be exact or subtree")

    def public(self) -> dict[str, str]:
        return {"kind": self.kind, "key": self.key, "mode": self.mode, "scope": self.scope}


def path_claim(path: str | Path, mode: ClaimMode, *, scope: ClaimScope = "exact", kind: str = "fs") -> ResourceClaim:
    return ResourceClaim(kind, canonical_path(path), mode, scope)


def coordination_claim(*, exclusive: bool = False) -> ResourceClaim:
    return ResourceClaim("coordination", "host", "write" if exclusive else "read", "exact")


def endpoint_claim(url: str) -> ResourceClaim:
    parsed = urlsplit(url)
    origin = f"{parsed.scheme.casefold()}://{(parsed.hostname or '').casefold()}:{parsed.port or ''}"
    digest = hashlib.sha256(origin.encode("utf-8")).hexdigest()
    return ResourceClaim("http", digest, "read", "exact")


def _path_overlap(first: ResourceClaim, second: ResourceClaim) -> bool:
    left = os.path.normcase(os.path.normpath(first.key))
    right = os.path.normcase(os.path.normpath(second.key))
    if first.scope == "exact" and second.scope == "exact":
        return left == right
    try:
        common = os.path.commonpath([left, right])
    except ValueError:
        return False
    if first.scope == "subtree" and second.scope == "subtree":
        return common == left or common == right
    if first.scope == "subtree":
        return common == left
    if second.scope == "subtree":
        return common == right
    return left == right


def claims_overlap(first: ResourceClaim, second: ResourceClaim) -> bool:
    if first.kind != second.kind:
        return False
    if first.kind in {"fs", "git", "cache", "cwd"}:
        return _path_overlap(first, second)
    if first.scope == "exact" and second.scope == "exact":
        return first.key == second.key
    left = tuple(part for part in first.key.replace("\\", "/").split("/") if part)
    right = tuple(part for part in second.key.replace("\\", "/").split("/") if part)
    if first.scope == "subtree" and second.scope == "subtree":
        shortest = min(len(left), len(right))
        return left[:shortest] == right[:shortest]
    if first.scope == "subtree":
        return right[: len(left)] == left
    if second.scope == "subtree":
        return left[: len(right)] == right
    return left == right


def claims_conflict(first: ResourceClaim, second: ResourceClaim) -> bool:
    if not claims_overlap(first, second):
        return False
    return first.mode == "write" or second.mode == "write"


def claim_sets_conflict(first: Sequence[ResourceClaim], second: Sequence[ResourceClaim]) -> bool:
    return any(claims_conflict(left, right) for left in first for right in second)


def canonical_claims(claims: Sequence[ResourceClaim]) -> tuple[ResourceClaim, ...]:
    return tuple(sorted(set(claims), key=lambda claim: (claim.kind, claim.key, claim.scope, claim.mode)))


RESOURCE_CAPABILITY_ENV = "COMPUTERPILOT_INTERNAL_RESOURCE_CAPABILITY"
RESOURCE_CAPABILITY_MAX_LENGTH = 16_384
_RESOURCE_CAPABILITY: ContextVar[str | None] = ContextVar("computerpilot_resource_capability", default=None)


def make_resource_capability(request_id: str, owner_token: str, db_path: Path) -> str:
    payload = json.dumps(
        {
            "v": 1,
            "request_id": request_id,
            "owner_token": owner_token,
            "db_path": str(db_path.resolve(strict=False)),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return "rc1." + base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _parse_resource_capability(token: str) -> tuple[str, str, Path]:
    from core.errors import ToolError

    if len(token) > RESOURCE_CAPABILITY_MAX_LENGTH or not token.startswith("rc1."):
        raise ToolError("resource_capability_invalid", "Internal resource capability is malformed.")
    encoded = token[4:]
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ToolError("resource_capability_invalid", "Internal resource capability is malformed.") from exc
    request_id = payload.get("request_id") if isinstance(payload, dict) else None
    owner_token = payload.get("owner_token") if isinstance(payload, dict) else None
    db_path = payload.get("db_path") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("v") != 1
        or not isinstance(request_id, str)
        or not 1 <= len(request_id) <= 200
        or not isinstance(owner_token, str)
        or not 1 <= len(owner_token) <= 200
        or not isinstance(db_path, str)
        or not db_path
        or not Path(db_path).is_absolute()
    ):
        raise ToolError("resource_capability_invalid", "Internal resource capability is malformed.")
    return request_id, owner_token, Path(db_path).resolve(strict=False)


def current_resource_capability() -> str | None:
    return _RESOURCE_CAPABILITY.get() or os.getenv(RESOURCE_CAPABILITY_ENV)


def native_resource_owner_alive(owner_token: str) -> bool | None:
    """True for verified live owners, False for proven death, None for unknown/non-native.

    Admission requires True for native tokens; recovery requires False. Inaccessible
    process metadata and malformed identities must never be treated as death proof.
    """

    if not owner_token.startswith("native-owner-"):
        return None
    parts = owner_token.split("-")
    if len(parts) != 5:
        return None
    try:
        pid, created = int(parts[2]), float(parts[3])
        if pid <= 0 or not math.isfinite(created) or created <= 0 or not parts[4]:
            return None
        if pid == os.getpid():
            return abs(psutil.Process().create_time() - created) < 0.01
        process = psutil.Process(pid)
        return (
            abs(process.create_time() - created) < 0.01
            and process.is_running()
            and process.status() != psutil.STATUS_ZOMBIE
        )
    except psutil.NoSuchProcess:
        return False
    except (ValueError, psutil.Error, OSError):
        return None


@contextmanager
def resource_capability(token: str) -> Iterator[None]:
    reset = _RESOURCE_CAPABILITY.set(token)
    try:
        yield
    finally:
        _RESOURCE_CAPABILITY.reset(reset)


def _claim_covers(parent: ResourceClaim, child: ResourceClaim) -> bool:
    if parent.kind != child.kind:
        return False
    if parent.mode == "read" and child.mode == "write":
        return False
    if parent.scope == "exact":
        return child.scope == "exact" and parent.key == child.key
    if parent.kind in {"fs", "git", "cache", "cwd"}:
        left = os.path.normcase(os.path.normpath(parent.key))
        right = os.path.normcase(os.path.normpath(child.key))
        try:
            return os.path.commonpath([left, right]) == left
        except ValueError:
            return False
    parent_parts = tuple(part for part in parent.key.replace("\\", "/").split("/") if part)
    child_parts = tuple(part for part in child.key.replace("\\", "/").split("/") if part)
    return child_parts[: len(parent_parts)] == parent_parts


def validate_resource_capability(
    token: str,
    requested: Sequence[ResourceClaim],
    store: WorkflowStore | None = None,
) -> WorkflowStore:
    from core.errors import ToolError
    from core.workflow_store import WorkflowStore


    request_id, owner_token, authority_path = _parse_resource_capability(token)
    authority = (
        store if store is not None and store.path.resolve(strict=False) == authority_path
        else WorkflowStore(authority_path, recover=False)
    )
    try:
        resource = authority.resource_request(request_id, expected_owner_token=owner_token)
    except ToolError as exc:
        if exc.code == "resource_request_not_found":
            raise ToolError("resource_capability_invalid", "Internal resource capability is no longer valid.") from exc
        raise
    if resource["state"] != "active" or resource["owner_token"] != owner_token:
        raise ToolError("resource_capability_invalid", "Internal resource capability is no longer active.")
    parents = tuple(ResourceClaim(**claim) for claim in resource["claims"])
    for child in requested:
        if not any(_claim_covers(parent, child) for parent in parents):
            raise ToolError(
                "resource_capability_scope_violation",
                "Nested managed action requested resources outside its parent capability.",
            )
    return authority


def record_native_dispatch_identity(pid: int) -> bool:
    """Persist the owned child identity so stale-claim recovery can prove dispatch.

    Only the original native owner process may record this marker. An inherited
    capability cannot replace its ancestor's evidence. False means no new
    identity was recorded; recovery must preserve existing ownership evidence.
    """

    token = current_resource_capability()
    if token is None:
        return False
    try:
        request_id, owner_token, db_path = _parse_resource_capability(token)
        # An inherited capability authorizes a nested action, not ownership
        # of the ancestor's crash-recovery marker.
        parts = owner_token.split("-")
        if (
            not owner_token.startswith("native-owner-") or len(parts) != 5
            or int(parts[2]) != os.getpid() or native_resource_owner_alive(owner_token) is not True
        ):
            return False
        created = psutil.Process(pid).create_time()
        from core.workflow_store import WorkflowStore

        return WorkflowStore(db_path, recover=False).record_resource_dispatch(
            request_id, owner_token=owner_token, process_pid=pid, process_created=created,
        )
    except Exception:
        return False


@dataclass(frozen=True, slots=True)
class DispatchAttempt:
    authority: WorkflowStore
    request_id: str
    owner_token: str
    dispatch_id: str

    def record(self, process: OwnedProcess) -> None:
        from core.errors import ToolError

        # A fast exit may make a PID observation unreliable. Leave the
        # durable pending marker until the owning cleanup settles the root.
        if process.poll() is not None:
            return
        try:
            created = psutil.Process(process.pid).create_time()
        except (psutil.Error, OSError):
            return
        if process.poll() is not None:
            return
        if not self.authority.record_dispatch_root(
            self.request_id, owner_token=self.owner_token, dispatch_id=self.dispatch_id,
            process_pid=process.pid, process_created=created, backend=process.ownership_backend,
        ):
            raise ToolError("resource_dispatch_record_failed", "Could not persist owned process identity.")

    def settle(self) -> None:
        from core.errors import ToolError

        if not self.authority.settle_resource_dispatch(
            self.request_id, owner_token=self.owner_token, dispatch_id=self.dispatch_id,
        ):
            raise ToolError("process_cleanup_incomplete", "Could not settle owned process dispatch evidence.")


def begin_owned_dispatch(store: WorkflowStore | None = None) -> DispatchAttempt | None:
    """Reserve distinct dispatch evidence under the active managed capability."""
    from core.errors import ToolError

    token = current_resource_capability()
    if token is None:
        return None
    request_id, owner, _ = _parse_resource_capability(token)
    authority = validate_resource_capability(token, (), store)
    attempt = DispatchAttempt(authority, request_id, owner, uuid.uuid4().hex)
    if not authority.begin_resource_dispatch(request_id, owner_token=owner, dispatch_id=attempt.dispatch_id):
        raise ToolError("resource_dispatch_record_failed", "Could not persist pre-spawn ownership evidence.")
    return attempt


def settle_owned_child_capacity(*, ownership_backend: str) -> None:
    """After owned tree cleanup, reclaim only identity-verified dead child permits.

    A quarantined parent remains an operator reconciliation boundary. Never
    clear its evidence implicitly just because a child has exited.
    """
    token = current_resource_capability()
    if token is None:
        return
    from core.workflow_store import WorkflowStore

    request_id, owner_token, db_path = _parse_resource_capability(token)
    authority = WorkflowStore(db_path, recover=False)
    request = authority.resource_request(request_id)
    if request["owner_token"] != owner_token or request["state"] != "active":
        return
    authority.release_dead_resource_capacity(
        request_id, owner_token=owner_token,
        settle_timeout_sec=1.5 if ownership_backend == "windows_job" else 0.0,
    )


def resource_requires_native_ownership(token: str | None = None, store: WorkflowStore | None = None) -> bool:
    from core.errors import ToolError

    inherited = token if token is not None else current_resource_capability()
    if inherited is None:
        return False
    authority = validate_resource_capability(inherited, (), store)
    request_id, owner_token, _ = _parse_resource_capability(inherited)
    resource = authority.resource_request(request_id, expected_owner_token=owner_token)
    if resource["workflow_id"] is not None:
        operation = authority.get_operation(str(resource["operation_id"]))
        if operation.get("dispatch_phase") != "may_dispatch":
            raise ToolError("workflow_dispatch_barrier_required", "Workflow process dispatch requires its durable barrier.")
    return True


# Only overlapping native requests borrow the same store. No persistent
# cache, shared SQLite connection, or second admission authority.
class _NativeStoreEntry:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.authority: WorkflowStore | None = None
        self.users = 0


_native_store_guard = threading.Lock()
_native_store_users: dict[Path, _NativeStoreEntry] = {}


@contextmanager
def _borrow_native_store(path: Path, explicit: WorkflowStore | None) -> Iterator[WorkflowStore]:
    if explicit is not None:
        yield explicit
        return
    from core.workflow_store import WorkflowStore

    key = path.resolve(strict=False)
    with _native_store_guard:
        entry = _native_store_users.setdefault(key, _NativeStoreEntry())
        entry.users += 1
    try:
        # Never hold the process-wide registry guard across database IO.
        with entry.lock:
            authority = entry.authority
            if authority is None:
                authority = WorkflowStore(key, recover=False)
                entry.authority = authority
        yield authority
    finally:
        with _native_store_guard:
            entry.users -= 1
            if entry.users == 0:
                del _native_store_users[key]


@contextmanager
def managed_resource_claims(
    claims: Sequence[ResourceClaim],
    *,
    category: str,
    timeout_sec: float = 60.0,
    db_path: Path | None = None,
    store: WorkflowStore | None = None,
    quarantine_on_error: bool = False,
    cancel_event: threading.Event | None = None,
    active_job_limit: int | None = None,
) -> Iterator[str]:
    """Coordinate one managed action or safely reuse an active parent capability."""

    from core.config import SETTINGS
    from core.errors import ToolError
    from core.timings import record_timing

    def quarantine(authority: WorkflowStore, request_id: str, owner_token: str) -> None:
        try:
            authority.quarantine_resource_request(
                request_id, owner_token=owner_token, reason="managed_effect_or_cleanup_unresolved",
            )
        except Exception as exc:
            raise ToolError("process_cleanup_incomplete", "Resource ownership quarantine could not be persisted.") from exc

    deadline = time.monotonic() + max(0.001, timeout_sec)
    last_hint: str | None = None

    def check_dispatch_boundary() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise ToolError("resource_admission_cancelled", "Resource admission was cancelled before dispatch.")
        if time.monotonic() >= deadline:
            raise ToolError(
                "resource_admission_timeout", "Timed out waiting for managed resources. This operation was not started.",
                hint=last_hint or "The admission deadline expired before dispatch. Check server_health and retry only if appropriate.",
            )

    canonical = canonical_claims(claims)
    if not canonical:
        raise ToolError("empty_resource_claims", "Managed resource coordination requires at least one claim.")
    inherited = current_resource_capability()
    if inherited is not None:
        authority = validate_resource_capability(inherited, canonical, store)
        check_dispatch_boundary()
        try:
            yield inherited
        except BaseException as exc:
            if not isinstance(exc, NativeOwnershipRequiredError) and (
                quarantine_on_error or (isinstance(exc, ToolError) and exc.code == "process_cleanup_incomplete")
            ):
                request_id, owner_token, _ = _parse_resource_capability(inherited)
                quarantine(authority, request_id, owner_token)
            raise
        return

    with _borrow_native_store(db_path or SETTINGS.workflow_db, store) as claim_store:
        request_id = f"native-resource-{uuid.uuid4().hex}"
        owner_token = f"native-owner-{os.getpid()}-{psutil.Process().create_time():.6f}-{uuid.uuid4().hex}"
        capability = make_resource_capability(request_id, owner_token, claim_store.path)
        admitted = False
        dispatch_allowed = False
        release_on_exit = True
        admission_started = time.perf_counter()
        try:
            while True:
                check_dispatch_boundary()
                result = claim_store.reserve_resource_claims(
                    request_id=request_id,
                    owner_token=owner_token,
                    claims=canonical,
                    category=category,
                    active_job_limit=active_job_limit,
                )
                if result["admitted"] is True:
                    admitted = True
                    check_dispatch_boundary()
                    break
                reason = result.get("reason")
                remaining = deadline - time.monotonic()
                hint = {
                    "resource_conflict": "Another managed operation already holds a conflicting claim. Check server_health and job_status.",
                    "job_capacity_exhausted": "Durable job resource capacity is exhausted. Check active and quarantined job claims.",
                    "older_conflicting_request": "An older conflicting request is ahead in the queue. Check server_health.",
                    "resource_policy_incompatible": "Check that the server and its workers use the same resource policy.",
                    "resource_quarantined": "Check server_health and reconcile the quarantined claim before retrying.",
                }.get(reason or "")
                blocker = result.get("blocker")
                if blocker and hint:
                    age_sec = blocker["age_sec"]
                    age = f", request age {age_sec}s" if age_sec is not None else ""
                    wait_sec = time.perf_counter() - admission_started
                    hint = f"Waited {wait_sec:.2f}s. Blocker {blocker['category']} ({blocker['state']}{age}). {hint}"
                last_hint = hint
                if reason == "resource_quarantined":
                    raise ToolError(
                        "resource_quarantined",
                        "Conflicting resource ownership is quarantined. Reconcile it before retrying; this operation was not dispatched.",
                        hint=hint,
                    )
                if remaining <= 0:
                    raise ToolError(
                        "resource_admission_timeout",
                        "Timed out waiting for managed resources. This operation was not started.",
                        hint=hint,
                    )
                time.sleep(min(0.05, remaining))
            record_timing("claim_wait", (time.perf_counter() - admission_started) * 1_000)
            with resource_capability(capability):
                check_dispatch_boundary()
                dispatch_allowed = True
                yield capability
        except BaseException as exc:
            if not dispatch_allowed:
                record_timing("claim_wait", (time.perf_counter() - admission_started) * 1_000, ok=False)
            if dispatch_allowed and not isinstance(exc, NativeOwnershipRequiredError) and (
                quarantine_on_error or (isinstance(exc, ToolError) and exc.code == "process_cleanup_incomplete")
            ):
                # Do not release even if persisting quarantine fails: the active claim still fences conflicts.
                release_on_exit = False
                quarantine(claim_store, request_id, owner_token)
                raise
            raise
        finally:
            if release_on_exit:
                released = claim_store.release_resource_request(request_id, owner_token=owner_token)
                if admitted and not released:
                    raise ToolError("process_cleanup_incomplete", "Managed resource ownership remains unresolved.")


@contextmanager
def managed_path_claims(
    *paths: str | Path, category: str, scope: ClaimScope = "exact", timeout_sec: float = 60.0,
) -> Iterator[str]:
    """Claim native writer paths before local locks and reject aliases changed while waiting."""

    from core.errors import ToolError

    claims = canonical_claims((coordination_claim(), *(path_claim(path, "write", scope=scope) for path in paths)))
    with managed_resource_claims(claims, category=category, timeout_sec=timeout_sec) as capability:
        current = canonical_claims((coordination_claim(), *(path_claim(path, "write", scope=scope) for path in paths)))
        if current != claims:
            raise ToolError("resource_path_changed", "Resource path changed while waiting for admission.")
        yield capability
