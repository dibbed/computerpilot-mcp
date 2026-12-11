"""Installed ComputerPilot CLI. Runtime state never lives inside site-packages."""
from __future__ import annotations

import argparse
import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description="ComputerPilot MCP installed runtime (stdio)")
    parser.add_argument("--state-dir", type=Path, required=True, help="Dedicated absolute state directory outside the installation")
    parser.add_argument("--profile", choices=("observer", "full"), default="observer")
    parser.add_argument(
        "--interaction-preview", action="store_true",
        help="Expose experimental interaction catalog (full profile only; stdio interaction calls are denied)",
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if sys.platform not in {"win32", "linux"}:
        parser.error("The installed package supports Windows and Linux only.")
    if args.interaction_preview and args.profile != "full":
        parser.error("Interaction preview requires the full profile.")
    if not args.state_dir.is_absolute():
        parser.error("Use an absolute, dedicated state directory.")
    state = args.state_dir.resolve()
    if state == ROOT or ROOT in state.parents or state in ROOT.parents:
        parser.error("State must be outside the installed runtime.")
    # Do not inherit a managed runtime or external provider configuration.
    for key in list(os.environ):
        if key.upper().startswith(("MCP_", "COMPUTERPILOT_")):
            os.environ.pop(key)
    os.environ.update(MCP_RUNTIME_STATE_DIR=str(state), MCP_RUNTIME_MEMORY_DIR=str(state / "memory"),
                      MCP_TOOL_PROFILE=args.profile, MCP_EXTENSIONS_ENABLED="0", MCP_AUTHORITY_MODE="split",
                      MCP_INTERACTION_PREVIEW="1" if args.interaction_preview else "0")
    sys.path.insert(0, str(ROOT))
    sys.argv = [str(ROOT / "main.py"), "--transport", "stdio", *(["--check"] if args.check else [])]
    runpy.run_path(str(ROOT / "main.py"), run_name="__main__")


if __name__ == "__main__":
    main()
