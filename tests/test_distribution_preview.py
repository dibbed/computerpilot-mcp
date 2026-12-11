import os
import runpy
import sys
from pathlib import Path

import pytest

import pypi_entrypoint
from scripts import bundle_entrypoint
from scripts.build_mcpb import manifest


@pytest.mark.parametrize("preview", [False, True])
def test_installed_preview_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, preview: bool) -> None:
    monkeypatch.setattr(pypi_entrypoint, "ROOT", tmp_path / "installation")
    monkeypatch.setattr(os, "environ", {"MCP_INTERACTION_PREVIEW": "1"})
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["computerpilot-mcp", "--state-dir", str(tmp_path / "state"),
                                    "--profile", "full"] + (["--interaction-preview"] if preview else []))
    monkeypatch.setattr(runpy, "run_path", lambda *args, **kwargs: {})
    pypi_entrypoint.main()
    assert os.environ["MCP_INTERACTION_PREVIEW"] == ("1" if preview else "0")


def test_installed_observer_rejects_preview(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "argv", ["computerpilot-mcp", "--state-dir", str(tmp_path / "state"),
                                    "--interaction-preview"])
    with pytest.raises(SystemExit) as exc:
        pypi_entrypoint.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("preview", [False, True])
def test_bundle_preview_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, preview: bool) -> None:
    monkeypatch.setattr(bundle_entrypoint, "ROOT", tmp_path / "installation")
    env = {"COMPUTERPILOT_BUNDLE_STATE_DIR": str(tmp_path / "state"),
           "COMPUTERPILOT_BUNDLE_PROFILE": "full", "MCP_INTERACTION_PREVIEW": "1"}
    if preview:
        env["COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW"] = "true"
    monkeypatch.setattr(os, "environ", env)
    bundle_entrypoint.configure()
    assert os.environ["MCP_INTERACTION_PREVIEW"] == ("1" if preview else "0")


@pytest.mark.parametrize("profile,value", [("observer", "true"), ("full", "garbage")])
def test_bundle_rejects_unsafe_preview_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, profile: str, value: str) -> None:
    monkeypatch.setattr(bundle_entrypoint, "ROOT", tmp_path / "installation")
    monkeypatch.setattr(os, "environ", {"COMPUTERPILOT_BUNDLE_STATE_DIR": str(tmp_path / "state"),
                                       "COMPUTERPILOT_BUNDLE_PROFILE": profile,
                                       "COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW": value})
    with pytest.raises(RuntimeError):
        bundle_entrypoint.configure()


def test_bundle_manifest_preview_default_off() -> None:
    config = manifest("0.12.0-rc.1")
    assert config["user_config"]["interaction_preview"]["default"] is False
    assert config["server"]["mcp_config"]["env"]["COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW"] == (
        "${user_config.interaction_preview}"
    )
