"""Stdio entrypoint for an extracted MCPB, with independent persistent state."""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def configure() -> None:
    if sys.platform not in {"win32", "linux"}:
        raise RuntimeError("The bundle supports Windows and Linux only.")
    raw = os.environ.get("COMPUTERPILOT_BUNDLE_STATE_DIR", "")
    if not raw or not Path(raw).is_absolute():
        raise RuntimeError("Set COMPUTERPILOT_BUNDLE_STATE_DIR to a dedicated absolute directory.")
    state = Path(raw).resolve()
    if state == ROOT or ROOT in state.parents or state in ROOT.parents:
        raise RuntimeError("Choose a dedicated state directory outside the extracted bundle.")
    profile = os.environ.get("COMPUTERPILOT_BUNDLE_PROFILE", "observer")
    if profile not in {"observer", "full"}:
        raise RuntimeError("Bundle profile must be observer or full.")
    preview = os.environ.get("COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW", "false").strip().casefold()
    if preview not in {"true", "false", "1", "0"}:
        raise RuntimeError("Interaction preview must be a boolean.")
    enabled = preview in {"true", "1"}
    if enabled and profile != "full":
        raise RuntimeError("Interaction preview requires the full profile.")
    # Do not silently inherit another runtime's database, claims or providers.
    for name in tuple(os.environ):
        if name.startswith(("MCP_", "COMPUTERPILOT_")):
            os.environ.pop(name, None)
    os.environ.update({
        "MCP_RUNTIME_STATE_DIR": str(state),
        "MCP_RUNTIME_MEMORY_DIR": str(state / "memory"),
        "MCP_TOOL_PROFILE": profile,
        "MCP_EXTENSIONS_ENABLED": "0",
        "MCP_INTERACTION_PREVIEW": "1" if enabled else "0",
    })


def main() -> None:
    configure()
    sys.path.insert(0, str(ROOT))
    sys.argv = [str(ROOT / "main.py"), "--transport", "stdio"]
    runpy.run_path(str(ROOT / "main.py"), run_name="__main__")


if __name__ == "__main__":
    main()
