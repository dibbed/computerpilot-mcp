"""Run the foreground qualification with an ordinary interactive token.

Only the hosted CI entrypoint may register a temporary, least-privilege
Task Scheduler job. No UAC, policy, account or input guard is modified.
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
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MEDIUM = 8192
LIMIT_SECONDS = 2100


class QualificationGuardError(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__("Ordinary medium-integrity interactive session unavailable; input is not permitted")
        self.reason = reason


def validate_handoff(payload: dict[str, Any], nonce: str, directory: Path) -> tuple[Path, str, str, int]:
    if set(payload) != {"nonce", "source", "backend", "runner_temp", "session"}:
        raise ValueError("Invalid qualification handoff")
    if not re.fullmatch(r"[a-f0-9]{32}", nonce) or payload["nonce"] != nonce:
        raise ValueError("Qualification nonce mismatch")
    source, backend, session = payload["source"], payload["backend"], payload["session"]
    if (not isinstance(source, str) or not re.fullmatch(r"[a-f0-9]{40}", source)
            or backend not in ("python", "rust") or type(session) is not int or session <= 0):
        raise ValueError("Invalid qualification identity")
    temp = Path(payload["runner_temp"])
    if not temp.is_absolute() or directory.resolve() != temp.resolve() / f"cp-foreground-launch-{nonce}":
        raise ValueError("Qualification handoff directory mismatch")
    return temp.resolve(), source, backend, session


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
    temp, source, backend, session = validate_handoff(json.loads(raw), nonce, directory)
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
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_", "CP_TEST_", "CP_RUN_"))}
        env.update(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_TEMP=str(temp))
        stage = "fixture_launch"
        with (directory / "worker.log").open("wb") as stream:
            status = subprocess.run(
                [sys.executable, "-B", "-m", "scripts.interaction_dedicated_acceptance",
                 "--dedicated-github-hosted-windows", "--suite", "foreground", "--backend", backend,
                 "--output", str(temp / "cp-interaction-foreground")],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                timeout=1800, check=False,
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


def scheduled_worker(directory: Path, nonce: str) -> int:
    import pythoncom
    import win32api
    from win32com.client import Dispatch

    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        service = Dispatch("Schedule.Service")
        service.Connect()
        folder = service.GetFolder("\\")
        definition = service.NewTask(0)
        user = win32api.GetUserNameEx(2)  # NameSamCompatible: current runner identity only.
        principal = definition.Principal
        principal.UserId = user
        principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
        principal.RunLevel = 0  # TASK_RUNLEVEL_LUA (least privilege)
        definition.Settings.Enabled = True
        definition.Settings.AllowDemandStart = True
        definition.Settings.ExecutionTimeLimit = "PT35M"
        definition.Settings.DisallowStartIfOnBatteries = False
        definition.Settings.StopIfGoingOnBatteries = False
        action = definition.Actions.Create(0)
        action.Path = sys.executable
        action.WorkingDirectory = str(ROOT)
        action.Arguments = subprocess.list2cmdline(
            ["-B", "-m", "scripts.interaction_hosted_foreground", "--worker", str(directory), "--nonce", nonce]
        )
        name = f"ComputerPilotQualification-{nonce}"
        # TASK_CREATE only, never replace an existing scheduled task.
        task = folder.RegisterTaskDefinition(name, definition, 2, user, None, 3)
        try:
            task.Run("")
            deadline = time.monotonic() + LIMIT_SECONDS
            result = directory / "result.json"
            idle_since: float | None = None
            while time.monotonic() < deadline:
                active = task.State in (2, 4)
                if result.is_file() and not active:
                    data = json.loads(result.read_text(encoding="utf-8"))
                    handoff = json.loads((directory / "handoff.json").read_text(encoding="utf-8"))
                    if (data.get("nonce") != nonce or data.get("source") != handoff["source"]
                            or type(data.get("exit_code")) is not int):
                        raise RuntimeError("Qualification result identity mismatch")
                    print(f"Foreground worker result: {data['exit_code']} ({data.get('reason')})", flush=True)
                    return int(data["exit_code"] != 0 or task.LastTaskResult != 0)
                if active:
                    idle_since = None
                elif idle_since is None:
                    idle_since = time.monotonic()
                elif time.monotonic() - idle_since > 15:
                    raise RuntimeError("Scheduled qualification ended without a worker receipt")
                time.sleep(.5)
            raise RuntimeError("Least-privilege interactive qualification did not settle")
        finally:
            try:
                if task.State in (2, 4):
                    task.Stop(0)
                    until = time.monotonic() + 10
                    while task.State in (2, 4) and time.monotonic() < until:
                        time.sleep(.25)
                    if task.State in (2, 4):
                        raise RuntimeError("Scheduled qualification cleanup is unresolved")
            finally:
                folder.DeleteTask(name, 0)
    finally:
        pythoncom.CoUninitialize()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--nonce")
    parser.add_argument("--backend", choices=("python", "rust"))
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise RuntimeError("Windows qualification only")
    if args.worker is not None:
        if args.nonce is None or args.backend is not None:
            raise ValueError("Invalid worker arguments")
        return worker(args.worker.resolve(), args.nonce)
    if (args.backend is None or args.nonce is not None or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("Only a disposable hosted CI runner may register a qualification task")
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
               "runner_temp": str(temp), "session": session}
    (directory / "handoff.json").write_text(json.dumps(payload), encoding="utf-8")
    level = integrity(os.getpid())
    print(f"Hosted runner integrity RID: {level}", flush=True)
    try:
        return worker(directory, nonce) if level == MEDIUM else scheduled_worker(directory, nonce)
    finally:
        log = directory / "worker.log"
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 32768))
                print(stream.read().decode("utf-8", errors="replace"), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
