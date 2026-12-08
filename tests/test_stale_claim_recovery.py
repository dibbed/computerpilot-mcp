"""Crash recovery for native command ownership left behind by a dead runtime."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from core.errors import ToolError
from core.resource_claims import ResourceClaim
from core.workflow_store import WorkflowStore

CLAIMS = [ResourceClaim("coordination", "host", "write", "exact")]


def _reserve(store: WorkflowStore, request_id: str, owner: str) -> None:
    result = store.reserve_resource_claims(
        request_id=request_id, owner_token=owner, claims=CLAIMS, category="native.command",
    )
    assert result["admitted"] is True


def test_inherited_capability_cannot_replace_parent_dispatch_identity(tmp_path: Path) -> None:
    from core.resource_claims import RESOURCE_CAPABILITY_ENV, make_resource_capability

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = f"native-owner-{os.getpid()}-{psutil.Process().create_time():.6f}-parent"
    _reserve(store, "parent", owner)
    root = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert store.record_resource_dispatch(
            "parent", owner_token=owner, process_pid=root.pid, process_created=psutil.Process(root.pid).create_time(),
        )
        env = os.environ.copy()
        env[RESOURCE_CAPABILITY_ENV] = make_resource_capability("parent", owner, store.path)
        code = (
            "import sys; from pathlib import Path; from core.executor import run_bounded; "
            "result=run_bounded([sys.executable,'-c','print(123)'],cwd=Path.cwd(),timeout_sec=10); "
            "assert result['ok'],result"
        )
        subprocess.run(
            [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env=env,
            timeout=20, check=True, capture_output=True,
        )
        assert store.resource_request("parent")["dispatch_pid"] == root.pid
    finally:
        root.kill()
        root.wait(timeout=10)
        store.release_resource_request("parent", owner_token=owner)


@pytest.mark.parametrize("recovery", ["startup", "lazy"])
def test_overlapping_dispatch_markers_never_prove_all_children_exited(tmp_path: Path, recovery: str) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-multiple"
    _reserve(store, "multiple", owner)
    first = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    second = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert store.record_resource_dispatch(
            "multiple", owner_token=owner, process_pid=first.pid, process_created=psutil.Process(first.pid).create_time(),
        )
        assert store.record_resource_dispatch(
            "multiple", owner_token=owner, process_pid=second.pid, process_created=psutil.Process(second.pid).create_time(),
        )
        second.kill()
        second.wait(timeout=10)
        assert first.poll() is None
        # The last recorded process exited, but the first one is still alive.
        # Recovery must retain the fence, not mistake one child for the whole tree.
        # Even another observation must not narrow previously ambiguous evidence.
        assert store.record_resource_dispatch(
            "multiple", owner_token=owner, process_pid=second.pid, process_created=123.0,
        )
        if recovery == "startup":
            store.recover_interrupted()
        else:
            result = store.reserve_resource_claims(
                request_id="contender", owner_token="contender", claims=CLAIMS, category="native.command",
            )
            assert result["admitted"] is False
            assert result["reason"] == "resource_quarantined"
        row = store.resource_request("multiple")
        assert row["state"] == "quarantined"
        assert row["reason"] == "stale_native_owner_dispatch_unknown"
        assert row["dispatch_pid"] is None
    finally:
        for child in (first, second):
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


@pytest.mark.parametrize("recovery", ["startup", "lazy"])
def test_dispatch_ledger_retains_each_root_until_all_are_dead(tmp_path: Path, recovery: str) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-ledger"
    _reserve(store, "ledger", owner)
    children = [subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"]) for _ in range(2)]
    try:
        for index, child in enumerate(children):
            assert store.begin_resource_dispatch("ledger", owner_token=owner, dispatch_id=str(index))
            assert store.record_dispatch_root(
                "ledger", owner_token=owner, dispatch_id=str(index), process_pid=child.pid,
                process_created=psutil.Process(child.pid).create_time(),
                backend="windows_job" if os.name == "nt" else "posix_process_group",
            )
        children[1].kill()
        children[1].wait(timeout=10)

        def recover() -> None:
            if recovery == "startup":
                store.recover_interrupted()
            else:
                # The production lazy reconciler is rate limited; advance
                # that observation boundary without a wall-clock sleep.
                store._last_runtime_reconcile = float("-inf")
                store.reserve_resource_claims(
                    request_id="contender", owner_token="contender", claims=CLAIMS, category="test",
                )

        recover()
        assert store.resource_request("ledger")["reason"] == "stale_native_owner_command_alive"
        children[0].kill()
        children[0].wait(timeout=10)
        recover()
        assert store.resource_request("ledger")["state"] == "released"
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


def test_dispatch_ledger_preserves_unrecorded_spawn_and_owner_fences(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-ledger"
    _reserve(store, "ledger", owner)
    assert store.begin_resource_dispatch("ledger", owner_token=owner, dispatch_id="finished")
    assert store.settle_resource_dispatch("ledger", owner_token=owner, dispatch_id="finished")
    assert not store.record_dispatch_root(
        "ledger", owner_token=owner, dispatch_id="finished", process_pid=1234,
        process_created=123.0, backend="windows_job",
    )
    assert store.begin_resource_dispatch("ledger", owner_token=owner, dispatch_id="unknown")
    assert not store.settle_resource_dispatch("ledger", owner_token="wrong", dispatch_id="unknown")
    store.recover_interrupted()
    assert store.resource_request("ledger")["reason"] == "stale_native_owner_dispatch_unknown"
    assert not store.settle_resource_dispatch("ledger", owner_token=owner, dispatch_id="unknown")


def test_active_owner_cannot_release_unsettled_dispatch(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "owner"
    _reserve(store, "live", owner)
    assert store.begin_resource_dispatch("live", owner_token=owner, dispatch_id="unsettled")
    assert not store.release_resource_request("live", owner_token=owner)
    row = store.resource_request("live")
    assert row["state"] == "quarantined"
    assert row["reason"] == "managed_effect_or_cleanup_unresolved"


@pytest.mark.parametrize("legacy", [False, True])
def test_manual_resolution_cannot_release_known_live_dispatch_root(tmp_path: Path, legacy: bool) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-manual"
    _reserve(store, "manual", owner)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(child.pid).create_time()
        if legacy:
            assert store.record_resource_dispatch("manual", owner_token=owner, process_pid=child.pid, process_created=created)
        else:
            assert store.begin_resource_dispatch("manual", owner_token=owner, dispatch_id="root")
            assert store.record_dispatch_root(
                "manual", owner_token=owner, dispatch_id="root", process_pid=child.pid,
                process_created=created, backend="windows_job" if os.name == "nt" else "posix_process_group",
            )
        store.recover_interrupted()
        with pytest.raises(ToolError) as raised:
            store.resolve_quarantined_resource_request(
                "manual", owner_token=owner, resolution="released", evidence="operator observed",
            )
        assert raised.value.code == "resource_children_unresolved"
        assert store.resource_request("manual")["state"] == "quarantined"
    finally:
        child.kill()
        child.wait(timeout=10)
    assert store.resolve_quarantined_resource_request(
        "manual", owner_token=owner, resolution="released", evidence="owned child exited",
    )["state"] == "released"


def test_child_quarantine_does_not_prevent_late_identity_and_settlement(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "owner"
    _reserve(store, "parent", owner)
    assert store.begin_resource_dispatch("parent", owner_token=owner, dispatch_id="root")
    assert store.reserve_capacity(
        admission_id="child", category="analyzer", owner_token="child-owner", weight=1,
        limit=1, resource_request_id="parent", resource_owner_token=owner,
    )["admitted"]
    store.quarantine_capacity("child", owner_token="child-owner")
    assert not store.begin_resource_dispatch("parent", owner_token=owner, dispatch_id="late")
    assert store.record_dispatch_root(
        "parent", owner_token=owner, dispatch_id="root", process_pid=1234,
        process_created=123.0, backend="windows_job",
    )
    assert store.settle_resource_dispatch("parent", owner_token=owner, dispatch_id="root")
    assert store.resource_request("parent")["state"] == "quarantined"
    assert not store.release_resource_request("parent", owner_token=owner)


def test_job_capacity_reconciles_dead_disjoint_native_owner(tmp_path: Path) -> None:
    from core.resource_claims import path_claim

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-jobcap"
    assert store.reserve_resource_claims(
        request_id="old", owner_token=owner, category="native.job",
        claims=(path_claim(tmp_path / "a", "write"),), active_job_limit=1,
    )["admitted"]
    assert store.begin_resource_dispatch("old", owner_token=owner, dispatch_id="finished")
    assert store.settle_resource_dispatch("old", owner_token=owner, dispatch_id="finished")
    assert store.reserve_resource_claims(
        request_id="new", owner_token="new", category="native.job",
        claims=(path_claim(tmp_path / "b", "write"),), active_job_limit=1,
    )["admitted"]
    assert store.resource_request("old")["state"] == "released"


def test_owned_cleanup_settles_only_verified_dead_descendant_dispatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "owner"
    _reserve(store, "parent", owner)
    children = [subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"]) for _ in range(2)]
    try:
        identities = [(child.pid, psutil.Process(child.pid).create_time()) for child in children]
        for index, (pid, created) in enumerate(identities):
            assert store.begin_resource_dispatch("parent", owner_token=owner, dispatch_id=str(index))
            assert store.record_dispatch_root(
                "parent", owner_token=owner, dispatch_id=str(index), process_pid=pid,
                process_created=created, backend="windows_job" if os.name == "nt" else "posix_process_group",
            )
        assert store.begin_resource_dispatch("parent", owner_token=owner, dispatch_id="unknown")
        children[0].kill()
        children[0].wait(timeout=10)
        assert store.settle_owned_descendant_dispatches("parent", owner_token="wrong", identities=identities) == 0
        original_init = psutil.Process.__init__

        def inaccessible_dead_child(process: psutil.Process, pid: int | None = None) -> None:
            if pid == children[0].pid:
                raise psutil.AccessDenied(pid)
            original_init(process, pid)

        # A completed Popen.wait() is not itself the store's independent
        # PID/creation-time death proof. A failed OS probe must retain the fence.
        with monkeypatch.context() as probe:
            probe.setattr(psutil.Process, "__init__", inaccessible_dead_child)
            assert store.settle_owned_descendant_dispatches("parent", owner_token=owner, identities=identities) == 0
        # On busy runners process enumeration can lag the wait handle. Give
        # independent verification a bounded window, without bypassing it or
        # accepting settlement of the still-live sibling.
        deadline = time.monotonic() + 5.0
        while True:
            assert children[1].poll() is None
            settled = store.settle_owned_descendant_dispatches("parent", owner_token=owner, identities=identities)
            if settled or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        assert settled == 1, "Exited descendant was not independently verified within five seconds"
        assert children[1].poll() is None
        children[1].kill()
        children[1].wait(timeout=10)
        # A dead sibling absent from the ownership snapshot remains fenced.
        assert store.settle_owned_descendant_dispatches("parent", owner_token=owner, identities=identities[:1]) == 0
        with sqlite3.connect(store.path) as db:
            assert dict(db.execute("SELECT dispatch_id,state FROM resource_dispatch_attempts")) == {
                "0": "settled", "1": "recorded", "unknown": "pending",
            }
        assert not store.release_resource_request("parent", owner_token=owner)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


def test_sequential_dispatch_markers_remain_recoverable(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-123.000000-sequential"
    _reserve(store, "sequential", owner)
    for _ in range(2):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            assert store.record_resource_dispatch(
                "sequential", owner_token=owner, process_pid=child.pid, process_created=psutil.Process(child.pid).create_time(),
            )
            assert store.resource_request("sequential")["dispatch_pid"] == child.pid
        finally:
            child.kill()
            child.wait(timeout=10)
    store.recover_interrupted()
    assert store.resource_request("sequential")["state"] == "released"


def test_dispatch_identity_that_exited_releases_the_claim(tmp_path: Path) -> None:
    token = "native-owner-999999-123.000000-dead"
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    _reserve(store, "stale-exited", token)
    assert store.record_resource_dispatch(
        "stale-exited", owner_token=token, process_pid=999997, process_created=123.0,
    )
    store.close()

    recovered = WorkflowStore(tmp_path / "workflows.sqlite3")
    row = recovered.resource_request("stale-exited")
    assert row["state"] == "released"
    assert row["reason"] == "stale_native_owner_command_exited"
    assert recovered.last_native_recovery == {"released": 1, "quarantined": 0}


def test_live_orphan_stays_fenced_until_it_exits(tmp_path: Path) -> None:
    token = "native-owner-999999-124.000000-orphan"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(child.pid).create_time()
        store = WorkflowStore(tmp_path / "workflows.sqlite3")
        _reserve(store, "stale-orphan", token)
        assert store.record_resource_dispatch(
            "stale-orphan", owner_token=token, process_pid=child.pid, process_created=created,
        )
        store.close()

        fenced = WorkflowStore(tmp_path / "workflows.sqlite3")
        row = fenced.resource_request("stale-orphan")
        assert row["state"] == "quarantined"
        assert row["reason"] == "stale_native_owner_command_alive"
        assert fenced.last_native_recovery == {"released": 0, "quarantined": 1}
        fenced.close()
    finally:
        child.kill()
        child.wait(timeout=10)

    released = WorkflowStore(tmp_path / "workflows.sqlite3")
    row = released.resource_request("stale-orphan")
    assert row["state"] == "released"
    assert row["reason"] == "stale_native_owner_command_exited"


def test_runtime_reconciliation_releases_an_orphan_that_exited_after_fencing(tmp_path: Path) -> None:
    """No second store construction may be needed to clear a proven-dead child."""

    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    token = "native-owner-999999-200.000000-runtime"
    _reserve(store, "runtime-exited", token)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    created = psutil.Process(child.pid).create_time()
    assert store.record_resource_dispatch(
        "runtime-exited", owner_token=token, process_pid=child.pid, process_created=created,
    )
    child.kill()
    child.wait(timeout=10)

    deadline = time.monotonic() + 8
    admitted = False
    while time.monotonic() < deadline:
        result = store.reserve_resource_claims(
            request_id="runtime-writer",
            owner_token="native-owner-999999-201.000000-writer",
            claims=CLAIMS,
            category="native.command",
        )
        if result["admitted"] is True:
            admitted = True
            break
        time.sleep(0.1)
    assert admitted, "stale native claim still blocked admission in the same runtime"
    row = store.resource_request("runtime-exited")
    assert (row["state"], row["reason"]) == ("released", "stale_native_owner_command_exited")
    assert store.runtime_native_recovery["released"] == 1


def test_runtime_reconciliation_keeps_a_live_orphan_fenced_until_it_exits(tmp_path: Path) -> None:
    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    token = "native-owner-999999-202.000000-live"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        created = psutil.Process(child.pid).create_time()
        _reserve(store, "runtime-live", token)
        assert store.record_resource_dispatch(
            "runtime-live", owner_token=token, process_pid=child.pid, process_created=created,
        )
        store.quarantine_resource_request(
            "runtime-live", owner_token=token, reason="stale_native_owner_command_alive",
        )

        blocked = store.reserve_resource_claims(
            request_id="runtime-blocked",
            owner_token="native-owner-999999-203.000000-blocked",
            claims=CLAIMS,
            category="native.command",
        )
        assert blocked["admitted"] is False
        assert blocked["reason"] == "resource_quarantined"
        assert store.resource_request("runtime-live")["state"] == "quarantined"
    finally:
        child.kill()
        child.wait(timeout=10)

    deadline = time.monotonic() + 8
    admitted = False
    while time.monotonic() < deadline:
        result = store.reserve_resource_claims(
            request_id="runtime-blocked",
            owner_token="native-owner-999999-203.000000-blocked",
            claims=CLAIMS,
            category="native.command",
        )
        if result["admitted"] is True:
            admitted = True
            break
        time.sleep(0.1)
    assert admitted, "claim was not reconciled after the fenced orphan exited"
    row = store.resource_request("runtime-live")
    assert (row["state"], row["reason"]) == ("released", "stale_native_owner_command_exited")


def test_runtime_reconciliation_preserves_markerless_ownership(tmp_path: Path) -> None:
    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    token = "native-owner-999999-204.000000-markerless"
    _reserve(store, "runtime-markerless", token)
    store.quarantine_resource_request(
        "runtime-markerless", owner_token=token, reason="stale_native_owner_command_alive",
    )

    blocked = store.reserve_resource_claims(
        request_id="runtime-markerless-writer",
        owner_token="native-owner-999999-205.000000-writer",
        claims=CLAIMS,
        category="native.command",
    )
    assert blocked["admitted"] is False
    assert blocked["reason"] == "resource_quarantined"
    row = store.resource_request("runtime-markerless")
    assert (row["state"], row["reason"]) == ("quarantined", "stale_native_owner_dispatch_unknown")


def test_runtime_reconciliation_never_releases_a_live_owner(tmp_path: Path) -> None:
    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    owner = psutil.Process()
    token = f"native-owner-{os.getpid()}-{owner.create_time():.6f}-liveowner"
    _reserve(store, "runtime-live-owner", token)

    blocked = store.reserve_resource_claims(
        request_id="runtime-live-owner-writer",
        owner_token="native-owner-999999-206.000000-writer",
        claims=CLAIMS,
        category="native.command",
    )
    assert blocked["admitted"] is False
    assert store.resource_request("runtime-live-owner")["state"] == "active"


def test_runtime_reconciliation_preserves_unresolved_effect_quarantine(tmp_path: Path) -> None:
    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    token = "native-owner-999999-207.000000-effects"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    created = psutil.Process(child.pid).create_time()
    _reserve(store, "runtime-effects", token)
    assert store.record_resource_dispatch(
        "runtime-effects", owner_token=token, process_pid=child.pid, process_created=created,
    )
    child.kill()
    child.wait(timeout=10)
    store.quarantine_resource_request(
        "runtime-effects", owner_token=token, reason="managed_effect_or_cleanup_unresolved",
    )

    blocked = store.reserve_resource_claims(
        request_id="runtime-effects-writer",
        owner_token="native-owner-999999-208.000000-writer",
        claims=CLAIMS,
        category="native.command",
    )
    assert blocked["admitted"] is False
    assert blocked["reason"] == "resource_quarantined"
    row = store.resource_request("runtime-effects")
    assert (row["state"], row["reason"]) == ("quarantined", "managed_effect_or_cleanup_unresolved")


def test_runtime_reconciliation_releases_a_never_dispatched_pending_claim(tmp_path: Path) -> None:
    path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(path, recover=False)
    blocker = store.reserve_resource_claims(
        request_id="runtime-blocker", owner_token="blocker", claims=CLAIMS, category="test",
    )
    assert blocker["admitted"] is True
    pending = store.reserve_resource_claims(
        request_id="runtime-pending",
        owner_token="native-owner-999999-209.000000-pending",
        claims=CLAIMS,
        category="native.command",
    )
    assert pending["admitted"] is False
    assert store.resource_request("runtime-pending")["state"] == "pending"
    store.release_resource_request("runtime-blocker", owner_token="blocker")

    deadline = time.monotonic() + 8
    admitted = False
    while time.monotonic() < deadline:
        result = store.reserve_resource_claims(
            request_id="runtime-pending-writer",
            owner_token="native-owner-999999-210.000000-writer",
            claims=CLAIMS,
            category="native.command",
        )
        if result["admitted"] is True:
            admitted = True
            break
        time.sleep(0.1)
    assert admitted
    row = store.resource_request("runtime-pending")
    assert (row["state"], row["reason"]) == ("released", "stale_native_owner_never_dispatched")


def test_missing_dispatch_marker_is_preserved_as_unknown(tmp_path: Path) -> None:
    token = "native-owner-999999-125.000000-unknown"
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    _reserve(store, "stale-unknown", token)
    store.close()

    recovered = WorkflowStore(tmp_path / "workflows.sqlite3")
    row = recovered.resource_request("stale-unknown")
    assert row["state"] == "quarantined"
    assert row["reason"] == "stale_native_owner_dispatch_unknown"


def test_live_owner_claim_is_not_released(tmp_path: Path) -> None:
    owner = psutil.Process()
    token = f"native-owner-{os.getpid()}-{owner.create_time():.6f}-live"
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    _reserve(store, "live-owner", token)
    store.close()

    recovered = WorkflowStore(tmp_path / "workflows.sqlite3")
    row = recovered.resource_request("live-owner")
    assert row["state"] == "active"
    assert recovered.last_native_recovery == {"released": 0, "quarantined": 0}


@pytest.mark.skipif(os.name == "nt", reason="POSIX SIGKILL of the owning runtime")
def test_sigkill_recovery_releases_after_owned_command_is_gone(tmp_path: Path) -> None:
    owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        token = f"native-owner-{owner.pid}-{psutil.Process(owner.pid).create_time():.6f}-killed"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            created = psutil.Process(child.pid).create_time()
            store = WorkflowStore(tmp_path / "workflows.sqlite3")
            _reserve(store, "sigkill-claim", token)
            assert store.record_resource_dispatch(
                "sigkill-claim", owner_token=token, process_pid=child.pid, process_created=created,
            )
            store.close()

            owner.kill()
            owner.wait(timeout=10)
            fenced = WorkflowStore(tmp_path / "workflows.sqlite3")
            assert fenced.resource_request("sigkill-claim")["reason"] == "stale_native_owner_command_alive"
            fenced.close()
        finally:
            child.kill()
            child.wait(timeout=10)

        released = WorkflowStore(tmp_path / "workflows.sqlite3")
        assert released.resource_request("sigkill-claim")["state"] == "released"
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=10)


def test_inaccessible_native_dispatch_identity_remains_fenced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999999-202.000000-inaccessible"
    _reserve(store, "inaccessible-child", owner)
    assert store.record_resource_dispatch(
        "inaccessible-child", owner_token=owner, process_pid=999997, process_created=123.0,
    )
    original = psutil.Process

    def inaccessible(pid: int | None = None) -> psutil.Process:
        if pid == 999997:
            raise psutil.AccessDenied(pid)
        return original(pid)

    monkeypatch.setattr(psutil, "Process", inaccessible)
    result = store.reserve_resource_claims(
        request_id="blocked-by-inaccessible-child", owner_token="other-owner", claims=CLAIMS, category="native.command",
    )
    assert result["admitted"] is False and result["reason"] == "resource_quarantined"
    row = store.resource_request("inaccessible-child")
    assert row["state"] == "quarantined" and row["reason"] == "stale_native_owner_command_alive"


@pytest.mark.parametrize("pending", [False, True])
def test_unknown_native_owner_does_not_release_or_authorize_new_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending: bool,
) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999998-123.000000-inaccessible"
    if pending:
        _reserve(store, "blocker", "test-owner")
        result = store.reserve_resource_claims(
            request_id="unknown-owner", owner_token=owner, claims=CLAIMS, category="native.command",
        )
        assert result["admitted"] is False
        assert store.release_resource_request("blocker", owner_token="test-owner")
    else:
        _reserve(store, "unknown-owner", owner)
        # Even a known-dead command does not prove that the owner has exited.
        assert store.record_resource_dispatch(
            "unknown-owner", owner_token=owner, process_pid=999997, process_created=123.0,
        )

    original = psutil.Process

    def inaccessible(pid: int | None = None) -> psutil.Process:
        if pid == 999998:
            raise psutil.AccessDenied(pid)
        return original(pid)

    monkeypatch.setattr(psutil, "Process", inaccessible)
    with pytest.raises(ToolError) as caught:
        store.resource_request("unknown-owner", expected_owner_token=owner)
    assert caught.value.code == "resource_capability_invalid"
    with pytest.raises(ToolError) as capacity:
        store.reserve_capacity(
            admission_id="unknown-child", category="analyzer", owner_token="child",
            weight=1, limit=1, resource_request_id="unknown-owner", resource_owner_token=owner,
        )
    assert capacity.value.code == "resource_capability_invalid"

    store.recover_interrupted()
    expected = "pending" if pending else "active"
    assert store.resource_request("unknown-owner")["state"] == expected
    result = store.reserve_resource_claims(
        request_id="contender", owner_token="other-owner", claims=CLAIMS, category="native.command",
    )
    assert result["admitted"] is False
    assert store.resource_request("unknown-owner")["state"] == expected
    assert store.last_native_recovery == {"released": 0, "quarantined": 0}


def test_startup_recovery_preserves_quarantine_reason_changed_during_owner_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import workflow_store

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999998-123.000000-race"
    _reserve(store, "startup-race", owner)
    assert store.record_resource_dispatch(
        "startup-race", owner_token=owner, process_pid=999997, process_created=123.0,
    )

    def owner_probe(token: str) -> bool:
        assert token == owner
        store.quarantine_resource_request(
            "startup-race", owner_token=owner, reason="managed_effect_or_cleanup_unresolved",
        )
        return False

    monkeypatch.setattr(workflow_store, "native_resource_owner_alive", owner_probe)
    store.recover_interrupted()
    row = store.resource_request("startup-race")
    assert row["state"] == "quarantined" and row["reason"] == "managed_effect_or_cleanup_unresolved"
    assert store.last_native_recovery == {"released": 0, "quarantined": 0}


def test_startup_recovery_uses_dispatch_marker_written_during_owner_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import workflow_store

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    owner = "native-owner-999998-123.000000-dispatch"
    _reserve(store, "late-marker", owner)

    def owner_probe(token: str) -> bool:
        assert token == owner
        assert store.record_resource_dispatch(
            "late-marker", owner_token=owner, process_pid=999997, process_created=123.0,
        )
        return False

    monkeypatch.setattr(workflow_store, "native_resource_owner_alive", owner_probe)
    monkeypatch.setattr(WorkflowStore, "_process_identity_alive", staticmethod(lambda pid, created: True))
    store.recover_interrupted()
    row = store.resource_request("late-marker")
    assert row["state"] == "quarantined" and row["reason"] == "stale_native_owner_command_alive"


@pytest.mark.parametrize("malformed_first", [False, True])
def test_startup_owner_cache_never_reuses_death_proof_for_empty_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, malformed_first: bool,
) -> None:
    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    valid = "native-owner-999998-123.000000-valid"
    malformed = "native-owner-999998-123.000000-"
    _reserve(store, "blocker", "test-owner")
    owners = [("valid", valid), ("malformed", malformed)]
    if malformed_first:
        owners.reverse()
    # Prevent incidental runtime reconciliation from affecting setup on slow CI.
    from core import workflow_store

    with monkeypatch.context() as setup:
        setup.setattr(workflow_store, "native_resource_owner_alive", lambda token: None)
        for request_id, owner in owners:
            result = store.reserve_resource_claims(
                request_id=request_id, owner_token=owner, claims=CLAIMS, category="native.command",
            )
            assert result["admitted"] is False
            assert store.resource_request(request_id)["state"] == "pending"
    assert store.release_resource_request("blocker", owner_token="test-owner")

    original = psutil.Process

    def dead(pid: int | None = None) -> psutil.Process:
        if pid == 999998:
            raise psutil.NoSuchProcess(pid)
        return original(pid)

    monkeypatch.setattr(psutil, "Process", dead)
    store.recover_interrupted()
    assert store.resource_request("valid")["state"] == "released"
    assert store.resource_request("malformed")["state"] == "pending"
    assert store.last_native_recovery == {"released": 1, "quarantined": 0}
