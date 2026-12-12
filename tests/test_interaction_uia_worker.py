"""UIA worker must be owned and bounded, not a blocking COM call in the server."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil
import pytest

from core.errors import ToolError
from core.interaction.models import DesktopAttach
from core.process_ownership import spawn_owned_process
from tools.desktop import interaction_worker as worker
from tools.desktop.interaction_adapter import DesktopInteractionDriver


def test_native_adapter_default_uses_owned_worker() -> None:
    assert DesktopInteractionDriver().service is None


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object test")
@pytest.mark.parametrize("crash", [False, True])
def test_watchdog_reaps_real_worker_on_timeout_or_crash(monkeypatch: pytest.MonkeyPatch, crash: bool) -> None:
    spawned: list[int] = []

    def spawn(command: Any, **kwargs: Any) -> Any:
        script = "import os; os._exit(37)" if crash else "import time; time.sleep(120)"
        proc = spawn_owned_process([sys.executable, "-c", script], **kwargs)
        spawned.append(proc.pid)
        return proc

    monkeypatch.setattr(worker, "spawn_owned_process", spawn)
    start = time.monotonic()
    call = worker.VerifyCall(window=DesktopAttach(pid=1, process_created=1.0, handle=1, session_id=1))
    with pytest.raises(ToolError) as error:
        worker.call_worker(call, timeout_sec=1.5)
    assert error.value.code == ("interaction_uia_worker_failed" if crash else "interaction_uia_worker_timeout")
    assert time.monotonic() - start < 15
    assert spawned and all(not psutil.pid_exists(pid) for pid in spawned)


def test_worker_rejects_untyped_input(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "tools.desktop.interaction_worker"],
        input=b'{"kind":"shell","command":"invalid"}', capture_output=True, timeout=15,
    )
    assert result.returncode != 0
    assert b"invalid" not in result.stdout


@pytest.mark.parametrize("mode", ["python", "rust", "auto"])
@pytest.mark.parametrize("managed", ["a" * 64, "disabled", None])
def test_worker_inherits_only_validated_backend_selection(
    monkeypatch: pytest.MonkeyPatch, mode: str, managed: str | None,
) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", mode)
    if managed is None:
        monkeypatch.delenv("MCP_NATIVE_MANAGED_SHA", raising=False)
    else:
        monkeypatch.setenv("MCP_NATIVE_MANAGED_SHA", managed)
    monkeypatch.setenv("MCP_EXTRA_HEADERS", "synthetic-private")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-private")
    env = worker._environment(mutation=False)
    assert env["MCP_NATIVE_BACKEND"] == mode
    assert env.get("MCP_NATIVE_MANAGED_SHA") == managed
    assert "MCP_EXTRA_HEADERS" not in env and "OPENAI_API_KEY" not in env


@pytest.mark.parametrize(("name", "value"), [
    ("MCP_NATIVE_BACKEND", "unknown"),
    ("MCP_NATIVE_MANAGED_SHA", "../untrusted-path"),
])
def test_worker_refuses_invalid_native_selector(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "python")
    monkeypatch.delenv("MCP_NATIVE_MANAGED_SHA", raising=False)
    monkeypatch.setenv(name, value)
    with pytest.raises(ToolError) as exc:
        worker._environment(mutation=False)
    assert exc.value.code == "interaction_uia_backend_invalid"


def test_worker_failure_protocol_keeps_only_bounded_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import json
    from types import SimpleNamespace

    class ProviderFailure(Exception):
        hresult = -2147467259

    call = worker.VerifyCall(window=DesktopAttach(pid=1, process_created=1.0, handle=1, session_id=1))
    output = io.BytesIO()
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(call.model_dump_json().encode())))
    monkeypatch.setattr(worker.sys, "stdout", SimpleNamespace(buffer=output))

    def fail(_call: Any) -> Any:
        raise ProviderFailure("private UI text, input and paths")

    monkeypatch.setattr(worker, "_execute", fail)
    assert worker.main() == 0
    reply = json.loads(output.getvalue())
    assert reply["ok"] is False and reply["not_dispatched"] is False
    assert reply["code"] == "interaction_uia_worker_failed"
    assert reply["diagnostic"] == "native_uia_worker_other_hr_80004005"
    assert b"private" not in output.getvalue()


def test_correlated_native_failure_stage_is_durable_without_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import recovery
    from core.errors import NativeUIAFailure
    from core.recovery_models import NativeUIATarget

    journal = recovery.OperationRecoveryJournal()
    journal.configure(tmp_path / "journal.jsonl", "fixture")
    monkeypatch.setattr(recovery, "OPERATION_RECOVERY", journal)
    target = NativeUIATarget(pid=os.getpid(), process_created=psutil.Process().create_time(),
                             window_handle=1, element_runtime_id=(42, 1))
    payload = b"synthetic request"
    with pytest.raises(ToolError) as error:
        with recovery.native_uia_mutation("ui_set_value", target, interaction_request=("fixture", "a" * 32),
                                           interaction_payload=payload):
            raise NativeUIAFailure("verify", TimeoutError("private UI contents"))
    assert error.value.code == "operation_outcome_uncertain"
    replay = journal.interaction_replay("fixture", "a" * 32, payload)
    assert replay is not None and replay["state"] == "uncertain" and replay["dispatch_stage"] == "may_dispatch"
    assert replay["uncertain_reason"] == "native_uia_verify_timeout_hr_none"
    assert "private UI" not in (tmp_path / "journal.jsonl").read_text(encoding="utf-8")
    assert "private UI" not in str(error.value)


@pytest.mark.parametrize("bind", [True, False])
def test_desktop_effect_identity_distinguishes_same_control_and_independent_oracle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bind: bool,
) -> None:
    from contextlib import nullcontext

    from core import recovery
    from core.recovery_models import NativeUIATarget
    from tools.desktop import uia

    journal = recovery.OperationRecoveryJournal()
    journal.configure(tmp_path / "journal.jsonl", "fixture")
    monkeypatch.setattr(recovery, "OPERATION_RECOVERY", journal)
    monkeypatch.setattr(uia, "OPERATION_RECOVERY", journal)
    monkeypatch.setattr(uia, "desktop_input_admission", lambda **kwargs: nullcontext())
    target = NativeUIATarget(pid=os.getpid(), process_created=psutil.Process().create_time(),
                             window_handle=1, element_runtime_id=(42, 1))
    service = uia.UIAutomationService(backend=object())  # type: ignore[arg-type]
    writes: list[str] = []
    observed: list[NativeUIATarget | None] = []
    monkeypatch.setattr(service, "_interaction_target", lambda *args, **kwargs: (object(), target))
    monkeypatch.setattr(service, "_interaction_pattern_action", lambda *args: ("ui_set_value", lambda: writes.append("one")))

    def verify(*args: Any, identity: NativeUIATarget | None = None) -> bool:
        observed.append(identity)
        # An independently named oracle can legitimately show the effect.
        # A same-control oracle must reject a replacement runtime ID.
        return bool(writes) and identity is None

    monkeypatch.setattr(service, "_interaction_expected", verify)
    request = dict(verb="fill", value="fixture", expected_locator=uia.ElementLocator(automation_id="fixture"),
                   property_name="value", expected="fixture", timeout_sec=.4, bind_expected_target=bind,
                   interaction_request=("fixture", "b" * 32), interaction_payload=b"synthetic request")
    def dispatch() -> None:
        service.interaction_dispatch(uia.WindowLocator(handle=1), uia.ElementLocator(automation_id="fixture"),
                                     target, **request)
    if bind:
        with pytest.raises(ToolError) as error:
            dispatch()
        assert error.value.code == "operation_outcome_uncertain"
        assert all(item == target for item in observed)
    else:
        dispatch()
        assert all(item is None for item in observed)
    replay = journal.interaction_replay("fixture", "b" * 32, b"synthetic request")
    assert replay is not None and replay["state"] == ("uncertain" if bind else "succeeded")
    assert writes == ["one"]


@pytest.mark.parametrize("expire_before_barrier", [True, False])
def test_semantic_deadline_at_durable_barrier_never_performs_or_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, expire_before_barrier: bool,
) -> None:
    from contextlib import nullcontext

    from core import recovery
    from core.interaction.engine import NotDispatched
    from core.recovery_models import NativeUIATarget
    from tools.desktop import uia

    journal = recovery.OperationRecoveryJournal()
    journal.configure(tmp_path / "deadline.jsonl", "fixture")
    monkeypatch.setattr(recovery, "OPERATION_RECOVERY", journal)
    monkeypatch.setattr(uia, "OPERATION_RECOVERY", journal)
    monkeypatch.setattr(uia, "desktop_input_admission", lambda **kwargs: nullcontext())
    target = NativeUIATarget(pid=os.getpid(), process_created=psutil.Process().create_time(),
                             window_handle=1, element_runtime_id=(42, 1))
    service = uia.UIAutomationService(backend=object())  # type: ignore[arg-type]
    writes: list[str] = []
    monkeypatch.setattr(service, "_interaction_target", lambda *args, **kwargs: (object(), target))
    monkeypatch.setattr(service, "_interaction_expected", lambda *args, **kwargs: False)
    monkeypatch.setattr(service, "_interaction_pattern_action", lambda *args: ("ui_set_value", lambda: writes.append("one")))
    clock = time.monotonic()
    now = clock
    monkeypatch.setattr(time, "monotonic", lambda: now)
    append = journal._append_unlocked_file

    def append_and_expire(record: dict[str, Any]) -> None:
        nonlocal now
        append(record)
        native = record.get("native") or {}
        if native.get("dispatch_stage") == ("prepared" if expire_before_barrier else "may_dispatch"):
            now = clock + 2.0

    monkeypatch.setattr(journal, "_append_unlocked_file", append_and_expire)
    locator = uia.ElementLocator(automation_id="fixture")
    payload = b"synthetic deadline"
    error_type = NotDispatched if expire_before_barrier else ToolError
    with pytest.raises(error_type) as error:
        service.interaction_dispatch(
            uia.WindowLocator(handle=1), locator, target, verb="fill", value="fixture",
            expected_locator=locator, property_name="value", expected="fixture",
            timeout_sec=1.0, interaction_request=("fixture", "c" * 32),
            interaction_payload=payload,
        )
    replay = journal.interaction_replay("fixture", "c" * 32, payload)
    assert replay is not None
    assert writes == []
    if expire_before_barrier:
        assert error.value.code == "interaction_deadline"
        assert replay["state"] == "failed" and replay["dispatch_stage"] == "prepared"
    else:
        assert error.value.code == "operation_outcome_uncertain"
        assert replay["state"] == "uncertain" and replay["dispatch_stage"] == "may_dispatch"
        assert replay["uncertain_reason"] == "native_uia_dispatch_timeout_hr_none"
