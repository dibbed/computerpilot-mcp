from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import interaction_hosted_foreground as hosted


def test_exact_handoff_and_reject_wrong_authority(tmp_path: Path) -> None:
    nonce = "1" * 32
    directory = tmp_path / f"cp-foreground-launch-{nonce}"
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "rust", "runner_temp": str(tmp_path), "session": 1, "suite": "foreground"}
    assert hosted.validate_handoff(payload, nonce, directory) == (tmp_path.resolve(), "a" * 40, "rust", 1, "foreground")
    for replacement in ({"nonce": "2" * 32}, {"source": "main"}, {"backend": "auto"}, {"session": 0},
                        {"session": True}, {"runner_temp": str(tmp_path / "other")}, {"command": "unexpected"}, {"suite": "arbitrary"}):
        with pytest.raises(ValueError):
            hosted.validate_handoff({**payload, **replacement}, nonce, directory)


@pytest.mark.parametrize(("level", "session"), [(12288, 1), (4096, 1), (8192, 2)])
def test_wrong_token_or_session_never_enters_desktop(
    monkeypatch: pytest.MonkeyPatch, level: int, session: int,
) -> None:
    from tools.desktop import interaction_adapter, interaction_physical

    monkeypatch.setattr(interaction_physical, "integrity", lambda _: level)
    monkeypatch.setattr(interaction_adapter, "windows_session_id", lambda _: session)
    monkeypatch.setattr(interaction_physical, "require_default_desktop", lambda: pytest.fail("Invalid scope entered"))
    with pytest.raises(hosted.QualificationGuardError, match="medium-integrity") as exc:
        hosted.require_medium_session(1)
    assert exc.value.reason == ("integrity_mismatch" if level != hosted.MEDIUM else "session_mismatch")

def test_worker_rejects_high_integrity_before_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nonce = "2" * 32
    directory = tmp_path / f"cp-foreground-launch-{nonce}"
    directory.mkdir()
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "python", "runner_temp": str(tmp_path), "session": 1, "suite": "foreground"}
    (directory / "handoff.json").write_text(json.dumps(payload), encoding="utf-8")

    def denied(session: int) -> None:
        assert session == 1
        raise RuntimeError("Not medium")

    monkeypatch.setattr(hosted, "require_medium_session", denied)
    monkeypatch.setattr(hosted.subprocess, "run", lambda *a, **k: pytest.fail("No fixture may launch"))
    with pytest.raises(RuntimeError, match="Not medium"):
        hosted.worker(directory, nonce)
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    assert result["exit_code"] == 1
    assert result["reason"] == "session_guard:RuntimeError"
    assert not (tmp_path / "cp-interaction-foreground").exists()


def test_no_worker_launch_outside_hosted_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hosted.sys, "platform", "win32")
    monkeypatch.setattr(hosted.sys, "argv", ["fixture", "--backend", "python"])
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(hosted, "restricted_worker", lambda *a: pytest.fail("No local worker may launch"))
    with pytest.raises(RuntimeError, match="disposable hosted"):
        hosted.main()


@pytest.mark.parametrize("level", [8192, 12288, 4096])
def test_hosted_worker_selects_only_same_or_lower_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: int,
) -> None:
    from scripts import interaction_acceptance
    from tools.desktop import interaction_adapter, interaction_physical

    monkeypatch.setattr(hosted.sys, "platform", "win32")
    monkeypatch.setattr(hosted.sys, "argv", ["fixture", "--backend", "python"])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("CP_SOAK_SHA", "a" * 40)
    monkeypatch.setattr(interaction_acceptance, "fingerprint", lambda: {"clean": True, "head": "a" * 40})
    monkeypatch.setattr(interaction_adapter, "windows_session_id", lambda _: 1)
    monkeypatch.setattr(interaction_physical, "require_default_desktop", lambda: None)
    monkeypatch.setattr(interaction_physical, "integrity", lambda _: level)
    seen: list[str] = []

    def direct(directory: Path, nonce: str) -> int:
        assert hosted.validate_handoff(json.loads((directory / "handoff.json").read_text()), nonce, directory)[3] == 1
        seen.append("direct")
        return 0

    def restricted(directory: Path, nonce: str) -> int:
        assert hosted.validate_handoff(json.loads((directory / "handoff.json").read_text()), nonce, directory)[3] == 1
        seen.append("restricted")
        return 0

    monkeypatch.setattr(hosted, "worker", direct)
    monkeypatch.setattr(hosted, "restricted_worker", restricted)
    monkeypatch.setattr(hosted, "scheduled_worker", lambda *a: pytest.fail("Task Scheduler returned an elevated token"), raising=False)
    if level == 4096:
        with pytest.raises(hosted.QualificationGuardError):
            hosted.main()
        assert seen == []
    else:
        assert hosted.main() == 0
        assert seen == (["direct"] if level == 8192 else ["restricted"])

def test_worker_entrypoint_cannot_self_authorize_local_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(hosted.sys, "platform", "win32")
    monkeypatch.setattr(hosted.sys, "argv", ["fixture", "--worker", str(tmp_path), "--nonce", "a" * 32])
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    monkeypatch.setattr(hosted, "worker", lambda *a: pytest.fail("No local worker may launch"))
    with pytest.raises(RuntimeError, match="disposable hosted"):
        hosted.main()


def test_worker_environment_does_not_inherit_authority(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in ("GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "MCP_CLIENT_AUTH_FILE",
                "CP_RUN_PHYSICAL_INTERACTION", "PYTHONPATH", "CP_SOAK_SHA"):
        monkeypatch.setenv(key, "untrusted")
    monkeypatch.setenv("PATH", "fixture-path")
    env = hosted._worker_environment("a" * 40, tmp_path)
    assert env["CP_SOAK_SHA"] == "a" * 40 and env["PATH"] == "fixture-path"
    assert env["RUNNER_TEMP"] == str(tmp_path)
    assert not any(value == "untrusted" for value in env.values())


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows access token contract")
def test_real_filtered_token_is_medium_non_elevated_without_gui() -> None:
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE | win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_ASSIGN_PRIMARY,
    )
    try:
        # This test only creates/queries a token handle. It never starts a
        # process, opens a desktop or sends any input, even on a personal host.
        reduced = hosted.filter_runner_token(token)
        try:
            hosted.verify_filtered_token(reduced, token)
            assert hosted._token_rid(reduced) == 8192
            assert not win32security.GetTokenInformation(reduced, win32security.TokenElevation)
            assert not win32security.GetTokenInformation(reduced, win32security.TokenUIAccess)
        finally:
            reduced.Close()
    finally:
        token.Close()


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows pipe access contract")
def test_reduced_token_can_create_its_own_pipe_when_inherited_dacl_lacks_user() -> None:
    import importlib

    api = importlib.import_module('_winapi')

    import win32api
    import win32con
    import win32security as security

    def pipe_roundtrip(token: Any) -> None:
        security.ImpersonateLoggedOnUser(token)
        try:
            read, write = api.CreatePipe(None, 0)
            try:
                api.WriteFile(write, b"probe")
                data, error = api.ReadFile(read, 5)
                assert data == b"probe" and error == 0
            finally:
                api.CloseHandle(read)
                api.CloseHandle(write)
        finally:
            security.RevertToSelf()

    source = security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE | win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_ASSIGN_PRIMARY,
    )
    try:
        # Simulate the inherited object default on an owned disposable token,
        # not on the process token or any existing object.
        inherited = hosted._create_reduced_token(source, lua=hosted._token_rid(source) == hosted.HIGH)
        try:
            acl = security.ACL()
            acl.AddAccessAllowedAce(security.ACL_REVISION, win32con.GENERIC_ALL,
                                    security.ConvertStringSidToSid("S-1-5-18"))
            security.SetTokenInformation(inherited, security.TokenDefaultDacl, acl)
            with pytest.raises(PermissionError) as denied:
                pipe_roundtrip(inherited)
            assert getattr(denied.value, 'winerror', None) == 5
            reduced = hosted.filter_runner_token(inherited)
            try:
                hosted.verify_filtered_token(reduced, inherited)
                pipe_roundtrip(reduced)
            finally:
                reduced.Close()
        finally:
            inherited.Close()
    finally:
        source.Close()


def test_high_runner_filter_requests_lua_and_removes_privileges(monkeypatch: pytest.MonkeyPatch) -> None:
    flags_seen: list[int] = []

    class Token:
        def Close(self) -> None:
            pass

    original, reduced = Token(), Token()

    def create(source: Token, flags: int, disabled: tuple[Any, ...], delete: Any, restrict: Any) -> Token:
        assert source is original
        assert disabled == (("S-1-5-32-544", 0),)
        assert not delete and not restrict
        flags_seen.append(flags)
        return reduced

    def verify(token: Token, source: Token) -> None:
        assert token is reduced and source is original
        # The high-integrity runner needs the OS's explicit LUA filtering,
        # not just manual privilege deletion and a lower integrity label.
        if flags_seen != [5]:
            raise hosted.QualificationGuardError("filtered_token_elevation")

    security = SimpleNamespace(
        TokenGroups=2, TokenIntegrityLevel=25, SE_GROUP_INTEGRITY=32, DISABLE_MAX_PRIVILEGE=1,
        GetTokenInformation=lambda *_: [("S-1-5-32-544", 4), ("S-1-5-32-545", 4)],
        ConvertSidToStringSid=lambda sid: sid, ConvertStringSidToSid=lambda sid: sid,
        SetTokenInformation=lambda *_: None, CreateRestrictedToken=create,
    )
    monkeypatch.setitem(sys.modules, "win32security", security)
    monkeypatch.setattr(hosted, "_token_rid", lambda _: 12288)
    monkeypatch.setattr(hosted, "verify_filtered_token", verify)
    monkeypatch.setattr(hosted, "_configure_owned_object_defaults", lambda token: None)
    assert hosted.filter_runner_token(original) is reduced


@pytest.mark.parametrize("current_passes", [True, False])
def test_hosted_token_probe_compares_without_launching(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], current_passes: bool,
) -> None:
    closed: list[str] = []

    class Token:
        def __init__(self, name: str) -> None:
            self.name = name

        def Close(self) -> None:
            closed.append(self.name)

    original, legacy, current = (Token(name) for name in ("source", "legacy", "current"))
    monkeypatch.setattr(hosted, "require_hosted_runner", lambda: None)
    monkeypatch.setattr(hosted, "_token_rid", lambda _: 12288)
    monkeypatch.setattr(hosted, "_create_reduced_token", lambda source, *, lua: current if lua else legacy)

    def verify(token: Token, source: Token) -> None:
        assert source is original
        if token is legacy or not current_passes:
            raise hosted.QualificationGuardError("filtered_token_identity_mismatch")

    monkeypatch.setattr(hosted, "verify_filtered_token", verify)
    monkeypatch.setattr(hosted, "_configure_owned_object_defaults", lambda token: None)
    monkeypatch.setattr(hosted.subprocess, "run", lambda *a, **k: pytest.fail("A probe must never launch a process"))
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCurrentProcess=lambda: 1))
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(
        TOKEN_QUERY=8, TOKEN_DUPLICATE=2, TOKEN_ADJUST_DEFAULT=128, TOKEN_ASSIGN_PRIMARY=1,
    ))
    monkeypatch.setitem(sys.modules, "win32security", SimpleNamespace(OpenProcessToken=lambda *_: original))
    if current_passes:
        assert hosted.probe_hosted_token() == 0
        assert "Current token filter passed" in capsys.readouterr().out
    else:
        with pytest.raises(hosted.QualificationGuardError):
            hosted.probe_hosted_token()
        assert "Current token filter passed" not in capsys.readouterr().out
    assert closed == ["legacy", "current", "source"]


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("TokenSessionId", 2, "filtered_token_identity_mismatch"),
    ("TokenUser", ("other", 0), "filtered_token_identity_mismatch"),
    ("TokenElevation", True, "filtered_token_identity_mismatch"),
    ("TokenUIAccess", True, "filtered_token_identity_mismatch"),
    ("TokenHasRestrictions", False, "filtered_token_identity_mismatch"),
    ("TokenGroups", [("S-1-5-32-544", 4)], "filtered_token_privileged_group"),
    ("TokenPrivileges", [("SeDebugPrivilege", 0)], "filtered_token_privileges_remain"),
])
def test_filtered_token_rejects_remaining_authority(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any, reason: str,
) -> None:
    info = {
        "TokenSessionId": 1, "TokenUser": ("user", 0), "TokenType": 1,
        "TokenElevation": False, "TokenUIAccess": False, "TokenHasRestrictions": True,
        "TokenGroups": [("S-1-5-32-544", 16)], "TokenPrivileges": [("SeChangeNotifyPrivilege", 0)],
    }
    source, reduced = dict(info), {**info, field: value}
    security = SimpleNamespace(
        **{key: key for key in info},
        TokenPrimary=1, SE_GROUP_ENABLED=4, SE_GROUP_USE_FOR_DENY_ONLY=16,
        GetTokenInformation=lambda token, key: token[key],
        ConvertSidToStringSid=lambda sid: sid,
        LookupPrivilegeName=lambda _, luid: luid,
    )
    monkeypatch.setitem(sys.modules, "win32security", security)
    monkeypatch.setattr(hosted, "_token_rid", lambda _: 8192)
    hosted.verify_filtered_token(source, source)
    with pytest.raises(hosted.QualificationGuardError) as exc:
        hosted.verify_filtered_token(reduced, source)
    assert exc.value.reason == reason

@pytest.mark.parametrize("failure", ["none", "child-token", "child-defaults", "job-assignment"])
def test_restricted_worker_checks_actual_child_before_resume_and_owns_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: str,
) -> None:
    from core import windows_job

    nonce = "3" * 32
    directory = tmp_path / f"cp-foreground-launch-{nonce}"
    directory.mkdir()
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "python", "runner_temp": str(tmp_path), "session": 1, "suite": "foreground"}
    (directory / "handoff.json").write_text(json.dumps(payload), encoding="utf-8")
    (directory / "result.json").write_text(json.dumps({
        "nonce": nonce, "source": "a" * 40, "exit_code": 0, "reason": "complete",
    }), encoding="utf-8")
    events: list[str] = []

    class Handle:
        def __init__(self, name: str) -> None:
            self.name = name

        def Close(self) -> None:
            events.append(f"close:{self.name}")

        def __int__(self) -> int:
            return 42

    original, reduced, child, thread, actual = (Handle(name) for name in ("source", "reduced", "child", "thread", "actual"))

    class Job:
        active = 1

        def assign_process_handle(self, handle: int) -> None:
            assert handle == 42
            events.append("assign")
            if failure == "job-assignment":
                raise OSError("Assignment denied")

        def active_process_count(self) -> int:
            return self.active

        def terminate(self) -> bool:
            events.append("terminate-job")
            self.active = 0
            return True

        def close(self) -> None:
            events.append("close:job")

    job = Job()

    def create_process(*args: Any) -> tuple[Handle, Handle, int, int]:
        assert args[0] is reduced and args[1] == hosted.sys.executable
        assert args[5] is False and args[6] == 1028
        assert args[9].lpDesktop == "winsta0\\Default"
        assert "--worker" in args[2] and str(directory) in args[2]
        events.append("create-suspended")
        return child, thread, 42, 43

    def verify(actual_token: Handle, original_token: Handle) -> None:
        assert actual_token is actual and original_token is original
        events.append("verify-child")
        if failure == "child-token":
            raise hosted.QualificationGuardError("filtered_token_identity_mismatch")

    def resume(handle: Handle) -> int:
        assert handle is thread
        assert events.index("assign") < events.index("verify-child")
        events.append("resume")
        job.active = 0
        return 1

    monkeypatch.setattr(hosted, "require_hosted_runner", lambda: None)
    monkeypatch.setattr(hosted, "_token_rid", lambda _: 12288)
    monkeypatch.setattr(hosted, "filter_runner_token", lambda _: reduced)
    monkeypatch.setattr(hosted, "verify_filtered_token", verify)
    def verify_defaults(token: Handle) -> None:
        assert token is actual
        events.append("verify-defaults")
        if failure == "child-defaults":
            raise hosted.QualificationGuardError("filtered_token_object_defaults")

    monkeypatch.setattr(hosted, "_verify_owned_object_defaults", verify_defaults)
    monkeypatch.setattr(windows_job.WindowsJob, "create", lambda: job)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCurrentProcess=lambda: "parent"))
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(
        TOKEN_QUERY=8, TOKEN_DUPLICATE=2, TOKEN_ADJUST_DEFAULT=128, TOKEN_ASSIGN_PRIMARY=1,
        CREATE_SUSPENDED=4, CREATE_UNICODE_ENVIRONMENT=1024,
    ))
    monkeypatch.setitem(sys.modules, "win32security", SimpleNamespace(
        TokenSessionId=12,
        GetTokenInformation=lambda token, kind: 1,
        OpenProcessToken=lambda handle, rights: original if handle == "parent" else actual,
    ))
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace(
        STARTUPINFO=lambda: SimpleNamespace(lpDesktop=""), CreateProcessAsUser=create_process,
        ResumeThread=resume, GetExitCodeProcess=lambda _: 0,
        TerminateProcess=lambda *_: events.append("terminate-suspended"),
    ))
    monkeypatch.setitem(sys.modules, "win32event", SimpleNamespace(
        WAIT_OBJECT_0=0, WaitForSingleObject=lambda *_: 0,
    ))
    if failure == "none":
        assert hosted.restricted_worker(directory, nonce) == 0
        assert events[:5] == ["create-suspended", "assign", "verify-child", "verify-defaults", "close:actual"]
        assert "resume" in events
        assert not any(event.startswith("terminate-") for event in events)
    else:
        with pytest.raises((OSError, hosted.QualificationGuardError)):
            hosted.restricted_worker(directory, nonce)
        assert "resume" not in events
        assert ("terminate-job" if failure in ("child-token", "child-defaults") else "terminate-suspended") in events
    assert all(f"close:{name}" in events for name in ("source", "reduced", "child", "thread", "job"))

@pytest.mark.parametrize("suite", ["foreground", "formal", "formal-generic", "formal-io"])
def test_worker_uses_only_fixed_qualification_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suite: str,
) -> None:
    from scripts import interaction_acceptance

    nonce = "4" * 32
    directory = tmp_path / f"cp-foreground-launch-{nonce}"
    directory.mkdir()
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "rust",
               "runner_temp": str(tmp_path), "session": 1, "suite": suite}
    (directory / "handoff.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(hosted, "require_medium_session", lambda session: None)
    monkeypatch.setattr(interaction_acceptance, "fingerprint", lambda: {"clean": True, "head": "a" * 40})
    seen: list[list[str]] = []

    def run(args: list[str], **kwargs: Any) -> Any:
        seen.append(args)
        assert kwargs["timeout"] == (5400 if suite == "formal" else 1800)
        assert kwargs["env"]["CP_SOAK_SHA"] == "a" * 40
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(hosted.subprocess, "run", run)
    assert hosted.worker(directory, nonce) == 0
    if suite in {"formal", "formal-generic", "formal-io"}:
        assert seen == [[hosted.sys.executable, "-B", "-m", "scripts.interaction_formal_acceptance",
                         "--backend", "rust", "--scope",
                         {"formal": "non-foreground", "formal-generic": "generic-apps", "formal-io": "io-diagnostic"}[suite],
                         "--execute-native", "--allow-partial",
                         "--output", str(tmp_path.resolve() / "cp-interaction-formal")]]
    else:
        assert seen == [[hosted.sys.executable, "-B", "-m", "scripts.interaction_dedicated_acceptance",
                         "--dedicated-github-hosted-windows", "--suite", "foreground", "--backend", "rust",
                         "--output", str(tmp_path.resolve() / "cp-interaction-foreground")]]
    assert json.loads((directory / "result.json").read_text(encoding="utf-8"))["exit_code"] == 0
