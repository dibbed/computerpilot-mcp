from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import interaction_hosted_foreground as hosted


def test_exact_handoff_and_reject_wrong_authority(tmp_path: Path) -> None:
    nonce = "1" * 32
    directory = tmp_path / f"cp-foreground-launch-{nonce}"
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "rust", "runner_temp": str(tmp_path), "session": 1}
    assert hosted.validate_handoff(payload, nonce, directory) == (tmp_path.resolve(), "a" * 40, "rust", 1)
    for replacement in ({"nonce": "2" * 32}, {"source": "main"}, {"backend": "auto"}, {"session": 0},
                        {"session": True}, {"runner_temp": str(tmp_path / "other")}, {"command": "unexpected"}):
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
    payload = {"nonce": nonce, "source": "a" * 40, "backend": "python", "runner_temp": str(tmp_path), "session": 1}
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


def test_no_scheduler_registration_outside_hosted_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hosted.sys, "platform", "win32")
    monkeypatch.setattr(hosted.sys, "argv", ["fixture", "--backend", "python"])
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(hosted, "scheduled_worker", lambda *a: pytest.fail("No local task may register"))
    with pytest.raises(RuntimeError, match="disposable hosted"):
        hosted.main()
