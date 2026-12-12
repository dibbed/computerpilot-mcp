"""Run the foreground qualification with an ordinary interactive token.

Only the hosted CI entrypoint may launch the fixed qualification worker
under a verified reduced primary token. No UAC, policy, account or input
guard is modified.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MEDIUM = 8192
HIGH = 12288
LIMIT_SECONDS = 2100
FORMAL_LIMIT_SECONDS = 5700


class QualificationGuardError(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__("Ordinary medium-integrity interactive session unavailable; input is not permitted")
        self.reason = reason


def validate_handoff(payload: dict[str, Any], nonce: str, directory: Path) -> tuple[Path, str, str, int, str]:
    if set(payload) != {"nonce", "source", "backend", "runner_temp", "session", "suite"}:
        raise ValueError("Invalid qualification handoff")
    if not re.fullmatch(r"[a-f0-9]{32}", nonce) or payload["nonce"] != nonce:
        raise ValueError("Qualification nonce mismatch")
    source, backend, session, suite = payload["source"], payload["backend"], payload["session"], payload["suite"]
    if (not isinstance(source, str) or not re.fullmatch(r"[a-f0-9]{40}", source)
            or backend not in ("python", "rust") or type(session) is not int or session <= 0
            or suite not in ("foreground", "formal", "formal-generic", "formal-io", "formal-foreground")):
        raise ValueError("Invalid qualification identity")
    temp = Path(payload["runner_temp"])
    if not temp.is_absolute() or directory.resolve() != temp.resolve() / f"cp-foreground-launch-{nonce}":
        raise ValueError("Qualification handoff directory mismatch")
    return temp.resolve(), source, backend, session, suite


def require_medium_session(session: int) -> None:
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_physical import integrity, require_default_desktop

    if integrity(os.getpid()) != MEDIUM:
        raise QualificationGuardError("integrity_mismatch")
    if windows_session_id(os.getpid()) != session:
        raise QualificationGuardError("session_mismatch")
    require_default_desktop()


def worker(directory: Path, nonce: str) -> int:
    with (directory / "handoff.json").open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Qualification handoff too large")
    temp, source, backend, session, suite = validate_handoff(json.loads(raw), nonce, directory)
    status = 1
    reason = "worker_unsettled"
    stage = "session_guard"
    try:
        # Never grant physical input based merely on the requested task RunLevel.
        require_medium_session(session)
        stage = "source_guard"
        from scripts.interaction_acceptance import fingerprint

        identity = fingerprint()
        if not identity["clean"] or identity["head"] != source:
            raise RuntimeError("Qualification source mismatch")
        env = _worker_environment(source, temp)
        stage = "fixture_launch"
        command = [sys.executable, "-B", "-m"]
        if suite in {"formal", "formal-generic", "formal-io", "formal-foreground"}:
            scope = {"formal": "non-foreground", "formal-generic": "generic-apps", "formal-io": "io-diagnostic",
                     "formal-foreground": "dedicated-foreground"}[suite]
            command += ["scripts.interaction_formal_acceptance", "--backend", backend,
                        "--scope", scope,
                        "--execute-native", "--allow-partial",
                        "--output", str(temp / "cp-interaction-formal")]
            timeout = 5400 if suite == "formal" else 1800
        else:
            command += ["scripts.interaction_dedicated_acceptance",
                        "--dedicated-github-hosted-windows", "--suite", "foreground", "--backend", backend,
                        "--output", str(temp / "cp-interaction-foreground")]
            timeout = 1800
        with (directory / "worker.log").open("wb") as stream:
            status = subprocess.run(
                command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                timeout=timeout, check=False,
            ).returncode
        reason = "complete" if status == 0 else "qualification_failed"
    except Exception as exc:
        reason = exc.reason if isinstance(exc, QualificationGuardError) else f"{stage}:{type(exc).__name__}"
        raise
    finally:
        partial = directory / "result.tmp"
        partial.write_text(json.dumps({"nonce": nonce, "source": source, "exit_code": status, "reason": reason}), encoding="utf-8")
        partial.replace(directory / "result.json")
    return status


def _token_rid(token: Any) -> int:
    import win32security as security

    sid, _ = security.GetTokenInformation(token, security.TokenIntegrityLevel)
    return int(sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1))


def _privileged_alias(sid: str) -> bool:
    # Disable all local built-in aliases other than ordinary Users.
    return sid.startswith("S-1-5-32-") and sid != "S-1-5-32-545"


def verify_filtered_token(token: Any, source: Any) -> None:
    """Check actual OS token facts, not requested privileges or a launch flag."""
    import win32security as security

    info = security.GetTokenInformation
    facts = {
        "integrity": _token_rid(token) == MEDIUM,
        "primary": info(token, security.TokenType) == security.TokenPrimary,
        "session": info(token, security.TokenSessionId) == info(source, security.TokenSessionId),
        "user": info(token, security.TokenUser)[0] == info(source, security.TokenUser)[0],
        "elevation": not bool(info(token, security.TokenElevation)),
        "ui_access": not bool(info(token, security.TokenUIAccess)),
        "restrictions": bool(info(token, security.TokenHasRestrictions)),
    }
    rejected = [name for name, valid in facts.items() if not valid]
    if rejected:
        # Fixed predicates only; never log SIDs, account names or token handles.
        print("Rejected reduced token predicates: " + ",".join(rejected), flush=True)
        raise QualificationGuardError("filtered_token_identity_mismatch")
    for sid, attrs in info(token, security.TokenGroups):
        if _privileged_alias(security.ConvertSidToStringSid(sid)):
            if attrs & security.SE_GROUP_ENABLED or not attrs & security.SE_GROUP_USE_FOR_DENY_ONLY:
                raise QualificationGuardError("filtered_token_privileged_group")
    if any(security.LookupPrivilegeName(None, luid) != "SeChangeNotifyPrivilege"
           for luid, _ in info(token, security.TokenPrivileges)):
        raise QualificationGuardError("filtered_token_privileges_remain")


# SDK LUA_TOKEN is not exported by all pywin32 builds.
_LUA_TOKEN = 0x4


def _create_reduced_token(source: Any, *, lua: bool) -> Any:
    import win32security as security

    if _token_rid(source) not in (MEDIUM, HIGH):
        raise QualificationGuardError("unsupported_runner_integrity")
    disabled = tuple(
        (sid, 0) for sid, _ in security.GetTokenInformation(source, security.TokenGroups)
        if _privileged_alias(security.ConvertSidToStringSid(sid))
    )
    # Explicit Windows limited-user filtering, never SANDBOX_INERT.
    flags = security.DISABLE_MAX_PRIVILEGE | (_LUA_TOKEN if lua else 0)
    token = security.CreateRestrictedToken(source, flags, disabled, (), ())
    try:
        # MIC is decreased (or unchanged), never increased. Do not change UAC,
        # accounts, desktop ACLs, AppLocker, or the system's security policy.
        security.SetTokenInformation(token, security.TokenIntegrityLevel,
                                     (security.ConvertStringSidToSid("S-1-16-8192"), security.SE_GROUP_INTEGRITY))
        return token
    except BaseException:
        token.Close()
        raise


def _verify_owned_object_defaults(token: Any) -> None:
    import win32con
    import win32security as security

    user = security.GetTokenInformation(token, security.TokenUser)[0]
    system = security.ConvertStringSidToSid("S-1-5-18")
    acl = security.GetTokenInformation(token, security.TokenDefaultDacl)
    if acl is None or acl.GetAceCount() != 2 or security.GetTokenInformation(token, security.TokenOwner) != user:
        raise QualificationGuardError("filtered_token_object_defaults")
    entries = [acl.GetAce(index) for index in range(acl.GetAceCount())]
    if (any(header != (security.ACCESS_ALLOWED_ACE_TYPE, 0) or mask != win32con.GENERIC_ALL
            for header, mask, _ in entries)
            or not any(sid == user for _, _, sid in entries)
            or not any(sid == system for _, _, sid in entries)):
        raise QualificationGuardError("filtered_token_object_defaults")


def _configure_owned_object_defaults(token: Any) -> None:
    """Set defaults for new objects of our disposable reduced token only."""
    import win32con
    import win32security as security

    # An inherited default DACL can refer to now deny-only administrative
    # groups. CreatePipe then denies even the process's own new pipe.
    # No existing object ACL, desktop, account or security policy is changed.
    user = security.GetTokenInformation(token, security.TokenUser)[0]
    if security.GetTokenInformation(token, security.TokenOwner) != user:
        security.SetTokenInformation(token, security.TokenOwner, user)
    acl = security.ACL()
    for sid in (user, security.ConvertStringSidToSid("S-1-5-18")):
        acl.AddAccessAllowedAce(security.ACL_REVISION, win32con.GENERIC_ALL, sid)
    security.SetTokenInformation(token, security.TokenDefaultDacl, acl)
    _verify_owned_object_defaults(token)


def filter_runner_token(source: Any) -> Any:
    """Derive and verify our own primary token; never borrow another identity."""
    token = _create_reduced_token(source, lua=_token_rid(source) == HIGH)
    try:
        verify_filtered_token(token, source)
        _configure_owned_object_defaults(token)
        return token
    except BaseException:
        token.Close()
        raise


def probe_hosted_token() -> int:
    """Compare the historical and current token filters on the same hosted OS.

    Only token handles are created; no child process or input can be launched.
    The legacy filter is diagnostic evidence, never a fallback for execution.
    """
    import win32api
    import win32con
    import win32security

    require_hosted_runner()
    with ExitStack() as stack:
        source = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE | win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_ASSIGN_PRIMARY,
        )
        stack.callback(source.Close)
        level = _token_rid(source)
        print(f"Token-only probe source RID: {level}", flush=True)
        if level == HIGH:
            try:
                legacy = _create_reduced_token(source, lua=False)
                try:
                    verify_filtered_token(legacy, source)
                finally:
                    legacy.Close()
            except Exception as exc:
                # The probe only records controlled status, never raw exception
                # text, SIDs, privileges, account names or handle contents.
                reason = exc.reason if isinstance(exc, QualificationGuardError) else type(exc).__name__
                print(f"Legacy non-LUA filter rejected: {reason}", flush=True)
            else:
                print("Legacy non-LUA filter passed token predicates", flush=True)
        current = filter_runner_token(source)
        try:
            print("Current token filter passed all predicates", flush=True)
        finally:
            current.Close()
    return 0


def _worker_environment(source: str, temp: Path) -> dict[str, str]:
    # Only the OS/interpreter environment needed by the fixed fixture. In
    # particular never inherit runner credentials, plugin keys or MCP authority.
    allowed = {
        "ALLUSERSPROFILE", "APPDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
        "COMPUTERNAME", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "OS",
        "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PUBLIC", "SYSTEMDRIVE", "SYSTEMROOT",
        "TEMP", "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE", "WINDIR",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_TEMP=str(temp), CP_SOAK_SHA=source)
    return env


def _worker_result(directory: Path, nonce: str, process_code: int) -> int:
    data = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    handoff = json.loads((directory / "handoff.json").read_text(encoding="utf-8"))
    if (data.get("nonce") != nonce or data.get("source") != handoff["source"]
            or type(data.get("exit_code")) is not int):
        raise RuntimeError("Qualification result identity mismatch")
    print(f"Foreground worker result: {data['exit_code']} ({data.get('reason')})", flush=True)
    return int(data["exit_code"] != 0 or process_code != 0)


def restricted_worker(directory: Path, nonce: str) -> int:
    """Launch only the fixed hosted fixture in a verified reduced primary token."""
    import win32api
    import win32con
    import win32event
    import win32process
    import win32security

    from core.windows_job import WindowsJob

    require_hosted_runner()
    temp, source, _, session, suite = validate_handoff(
        json.loads((directory / "handoff.json").read_text(encoding="utf-8")), nonce, directory,
    )
    with ExitStack() as stack:
        original = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE | win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_ASSIGN_PRIMARY,
        )
        stack.callback(original.Close)
        if _token_rid(original) != HIGH or win32security.GetTokenInformation(original, win32security.TokenSessionId) != session:
            raise QualificationGuardError("restricted_launcher_identity_mismatch")
        token = filter_runner_token(original)
        stack.callback(token.Close)
        job = WindowsJob.create()
        stack.callback(job.close)
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = "winsta0\\Default"
        command = subprocess.list2cmdline(
            [sys.executable, "-B", "-m", "scripts.interaction_hosted_foreground", "--worker", str(directory), "--nonce", nonce]
        )
        process, thread, _, _ = win32process.CreateProcessAsUser(
            token, sys.executable, command, None, None, False,
            win32con.CREATE_SUSPENDED | win32con.CREATE_UNICODE_ENVIRONMENT,
            _worker_environment(source, temp), str(ROOT), startup,
        )
        stack.callback(process.Close)
        stack.callback(thread.Close)
        assigned = False
        try:
            job.assign_process_handle(int(process))
            assigned = True
            actual = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
            try:
                verify_filtered_token(actual, original)
                _verify_owned_object_defaults(actual)
            finally:
                actual.Close()
            print("Verified reduced worker token: medium integrity, same user/session, no elevation or UIAccess.", flush=True)
            if win32process.ResumeThread(thread) != 1:
                raise RuntimeError("Restricted qualification worker did not resume exactly once")
            limit = FORMAL_LIMIT_SECONDS if suite == "formal" else LIMIT_SECONDS
            if win32event.WaitForSingleObject(process, limit * 1000) != win32event.WAIT_OBJECT_0:
                raise RuntimeError("Restricted qualification did not settle")
            if job.active_process_count():
                raise RuntimeError("Restricted qualification left owned descendants")
            return _worker_result(directory, nonce, win32process.GetExitCodeProcess(process))
        finally:
            # Assignment and token validation happen while suspended. On any
            # failure terminate the exact owned tree, or the not-yet-run child.
            if assigned:
                if job.active_process_count() and not job.terminate():
                    raise RuntimeError("Restricted qualification termination failed")
                until = time.monotonic() + 10
                while job.active_process_count() and time.monotonic() < until:
                    time.sleep(.05)
                if job.active_process_count():
                    raise RuntimeError("Restricted qualification cleanup is unresolved")
            else:
                win32process.TerminateProcess(process, 1)
            if win32event.WaitForSingleObject(process, 10000) != win32event.WAIT_OBJECT_0:
                raise RuntimeError("Restricted qualification worker cleanup is unresolved")


def require_hosted_runner() -> None:
    if (sys.platform != "win32" or not __debug__ or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("Only a disposable hosted CI runner may launch a qualification worker")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--nonce")
    parser.add_argument("--backend", choices=("python", "rust"))
    parser.add_argument("--suite", choices=("foreground", "formal", "formal-generic", "formal-io", "formal-foreground"))
    parser.add_argument("--probe-token", action="store_true", help="Hosted CI token-only diagnostic; no input")
    args = parser.parse_args()
    require_hosted_runner()
    if args.worker is not None:
        if args.nonce is None or args.backend is not None or args.probe_token or args.suite is not None:
            raise ValueError("Invalid worker arguments")
        return worker(args.worker.resolve(), args.nonce)
    if args.probe_token:
        if args.backend is not None or args.nonce is not None or args.suite is not None:
            raise ValueError("Invalid token probe arguments")
        from scripts.interaction_acceptance import fingerprint

        identity = fingerprint()
        if not identity["clean"] or identity["head"] != os.environ["CP_SOAK_SHA"]:
            raise RuntimeError("Qualification source mismatch")
        return probe_hosted_token()
    if args.backend is None or args.nonce is not None:
        raise ValueError("Invalid launcher arguments")
    from scripts.interaction_acceptance import fingerprint
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_physical import integrity, require_default_desktop

    require_default_desktop()
    identity = fingerprint()
    if not identity["clean"] or identity["head"] != os.environ["CP_SOAK_SHA"]:
        raise RuntimeError("Qualification source mismatch")
    session = windows_session_id(os.getpid())
    if session <= 0:
        raise RuntimeError("No interactive runner session")
    temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    nonce = uuid.uuid4().hex
    directory = temp / f"cp-foreground-launch-{nonce}"
    directory.mkdir(exist_ok=False)
    payload = {"nonce": nonce, "source": identity["head"], "backend": args.backend,
               "runner_temp": str(temp), "session": session, "suite": args.suite or "foreground"}
    (directory / "handoff.json").write_text(json.dumps(payload), encoding="utf-8")
    level = integrity(os.getpid())
    print(f"Hosted runner integrity RID: {level}", flush=True)
    try:
        if level == MEDIUM:
            return worker(directory, nonce)
        if level == HIGH:
            return restricted_worker(directory, nonce)
        raise QualificationGuardError("unsupported_runner_integrity")
    finally:
        log = directory / "worker.log"
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 32768))
                print(stream.read().decode("utf-8", errors="replace"), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
