from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from core.workflow_actions import ACTION_HANDLERS, ActionCancelled, ActionContext, execute_action
from core.workflows import NATIVE_ONLY_ROUTING, StepDefinition, WorkflowDefinition, WorkflowExecutor, WorkflowState, WorkflowStore


def test_durable_job_submission_timeout_is_stable_across_attempt_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import workflow_actions

    submitted: list[float] = []

    class FakeJobStore:
        def submit(self, command: object, cwd: object, timeout_sec: float, key: str,
                   encoding: str, *, _resource_capability: str | None = None) -> dict[str, object]:
            submitted.append(timeout_sec)
            return {"job_id": "stable-job", "status": "succeeded", "exit_code": 0}

    monkeypatch.setattr(workflow_actions, "JobStore", FakeJobStore)
    monkeypatch.setattr(workflow_actions, "ensure_job_scheduler", lambda store: None)
    context = ActionContext(
        workflow_id="w", operation_id="o", is_cancel_requested=lambda: False,
        persist_external_ref=lambda value: None, persist_intent_evidence=lambda value: None,
        durable_job_timeout_sec=5.0,
    )
    arguments = {"executable": "fake", "args": [], "cwd": str(tmp_path), "idempotency_key": "shared"}
    workflow_actions._run_durable_job(arguments, 4.9, context)
    workflow_actions._run_durable_job(arguments, 4.4, context)
    assert submitted == [5.0, 5.0]


def test_running_workflow_enters_cancelling_then_stops_after_completed_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkflowStore(tmp_path / "workflows.db")
    workflow = store.create(
        WorkflowDefinition(
            "cancel-deferred",
            (
                StepDefinition("first", "check_file", {"path": "unused"}),
                StepDefinition("second", "check_file", {"path": "unused"}),
            ),
        ),
        initial_state=WorkflowState.QUEUED,
    )
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def deferred(arguments: dict[str, object], timeout: float) -> dict[str, object]:
        nonlocal calls
        del arguments, timeout
        calls += 1
        started.set()
        assert release.wait(timeout=5)
        return {"ok": True}

    monkeypatch.setitem(ACTION_HANDLERS, "check_file", deferred)
    executor = WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING)
    workflow_id = str(workflow["workflow_id"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(executor.execute, workflow_id, owner_id="worker-a")
        assert started.wait(timeout=5)
        current = store.get(workflow_id)
        requested = store.request_cancel(workflow_id, current["version"], reason="operator request")
        assert requested["state"] == "cancelling"
        assert requested["cancel_requested_at"]
        release.set()
        result = future.result(timeout=10)

    assert result["state"] == "cancelled"
    assert calls == 1
    operations = store.list_operations(workflow_id)["items"]
    assert operations[0]["state"] == "succeeded"
    assert operations[1]["state"] == "created"
    assert store.get(workflow_id)["steps"][0]["state"] == "completed"


def test_cancel_during_long_read_only_verification_preserves_result_then_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkflowStore(tmp_path / "workflows.db")
    workflow = store.create(
        WorkflowDefinition(
            "cancel-verification",
            (
                StepDefinition(
                    "verify",
                    "verify_changes",
                    {"cwd": str(tmp_path), "checks": ["syntax"]},
                ),
                StepDefinition("after", "check_file", {"path": "unused"}),
            ),
        ),
        initial_state=WorkflowState.QUEUED,
    )
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def long_verification(arguments: dict[str, object], timeout: float) -> dict[str, object]:
        nonlocal calls
        del arguments, timeout
        calls += 1
        started.set()
        assert release.wait(timeout=5)
        return {"ok": True, "stages": []}

    monkeypatch.setitem(ACTION_HANDLERS, "verify_changes", long_verification)
    workflow_id = str(workflow["workflow_id"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING).execute, workflow_id, owner_id="worker-verify")
        assert started.wait(timeout=5)
        current = store.get(workflow_id)
        requested = store.request_cancel(workflow_id, int(current["version"]), reason="stop verification")
        assert requested["state"] == "cancelling"
        release.set()
        result = future.result(timeout=10)

    assert result["state"] == "cancelled"
    assert calls == 1
    operations = store.list_operations(workflow_id)["items"]
    assert operations[0]["state"] == "succeeded"
    assert operations[1]["state"] == "created"
    assert store.get(workflow_id)["steps"][0]["state"] == "completed"


def test_action_context_propagates_cooperative_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkflowStore(tmp_path / "workflows.db")
    workflow = store.create(
        WorkflowDefinition(
            "cancel-cooperative",
            (
                StepDefinition(
                    "job",
                    "run_durable_job",
                    {"executable": "python", "idempotency_key": "cancel-job"},
                    postcondition={"kind": "job_request_key_intent"},
                ),
            ),
        ),
        initial_state=WorkflowState.QUEUED,
    )
    entered = threading.Event()
    observed = threading.Event()
    release = threading.Event()

    def cooperative(arguments: dict[str, object], timeout: float, context: ActionContext) -> dict[str, object]:
        del arguments, timeout
        entered.set()
        while not context.is_cancel_requested():
            threading.Event().wait(0.01)
        observed.set()
        # Keep the action in flight until the caller has inspected the
        # cancelling state. request_cancel returns a fresh read after commit.
        assert release.wait(timeout=5)
        raise ActionCancelled("cancel observed")

    monkeypatch.setitem(ACTION_HANDLERS, "run_durable_job", cooperative)
    workflow_id = str(workflow["workflow_id"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING).execute, workflow_id, owner_id="worker-a")
        assert entered.wait(timeout=5)
        current = store.get(workflow_id)
        try:
            assert store.request_cancel(workflow_id, current["version"])["state"] == "cancelling"
            assert observed.wait(timeout=5)
        finally:
            release.set()
        result = future.result(timeout=10)

    assert result["state"] == "cancelled"
    operation = store.list_operations(workflow_id)["items"][0]
    assert operation["state"] == "cancelled"
    assert store.get(workflow_id)["steps"][0]["state"] == "cancelled"


def test_durable_job_handler_requests_underlying_job_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeJobStore:
        cancelled = False

        def submit(
            self, command: list[str], cwd: Path, timeout: float, request_key: str, encoding: str,
            *, _resource_capability: str | None = None,
        ) -> dict[str, Any]:
            del command, cwd, timeout, request_key, encoding
            assert _resource_capability is None
            return {"job_id": "a" * 32, "status": "running", "version": 1, "exit_code": None}

        def get(self, job_id: str) -> dict[str, Any]:
            del job_id
            return {
                "job_id": "a" * 32,
                "status": "cancelled" if self.cancelled else "running",
                "version": 2 if self.cancelled else 1,
                "exit_code": None,
            }

        def cancel(self, job_id: str) -> dict[str, Any]:
            calls.append(job_id)
            self.cancelled = True
            return self.get(job_id)

        def wait(self, job_id: str, after_version: int, timeout: float) -> dict[str, Any]:
            del after_version, timeout
            return {"changed": False, "timed_out": True, **self.get(job_id)}

    monkeypatch.setattr("core.workflow_actions.JobStore", FakeJobStore)
    monkeypatch.setattr("core.workflow_actions.ensure_job_scheduler", lambda store: None)
    context = ActionContext(
        workflow_id="wf",
        operation_id="op",
        is_cancel_requested=lambda: True,
        persist_external_ref=lambda value: None,
        persist_intent_evidence=lambda value: None,
    )

    with pytest.raises(ActionCancelled):
        execute_action(
            "run_durable_job",
            {"executable": "python", "idempotency_key": "request-key", "cwd": "."},
            5,
            context,
        )

    assert calls == ["a" * 32]
