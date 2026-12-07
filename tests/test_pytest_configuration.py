from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 CI
    import tomli as tomllib


def test_pytest_basetemp_is_isolated_from_live_agent_state() -> None:
    root = Path(__file__).resolve().parent.parent
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    pytest_options = config["tool"]["pytest"]["ini_options"]
    addopts = str(pytest_options.get("addopts", ""))
    cache_dir = str(pytest_options.get("cache_dir", ""))
    normalized = addopts.replace("\\", "/")
    normalized_cache = cache_dir.replace("\\", "/")
    assert "--basetemp=.pytest-tmp" in normalized
    assert ".agent_state" not in normalized
    assert normalized_cache == ".pytest_cache"
    assert ".agent_state" not in normalized_cache


def test_complexity_budget_rejects_new_and_growing_high_complexity_functions() -> None:
    from scripts.complexity_budget import violations

    old = {"core/a.py::old": 42, "core/a.py::reduced": 30}
    assert violations({"core/a.py::old": 42, "core/a.py::reduced": 27}, old) == []
    assert violations({"core/a.py::old": 43, "core/a.py::new": 26}, old) == [
        "core/a.py::new: complexity 26 exceeds 25",
        "core/a.py::old: complexity 43 exceeds 42",
    ]


def test_default_runtime_state_is_isolated_before_import_and_in_child() -> None:
    from core.config import PROJECT_ROOT, SETTINGS, Settings

    state = Path(os.environ["MCP_RUNTIME_STATE_DIR"])
    memory = Path(os.environ["MCP_RUNTIME_MEMORY_DIR"])
    assert state != PROJECT_ROOT / ".agent_state"
    assert memory != PROJECT_ROOT / "memory"
    assert SETTINGS.state_dir == Settings().state_dir == state
    assert SETTINGS.memory_dir == Settings().memory_dir == memory
    child = subprocess.run(
        [sys.executable, "-c",
         "from core.config import SETTINGS; print(SETTINGS.state_dir); print(SETTINGS.memory_dir)"],
        cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=15, check=True,
    )
    assert child.stdout.splitlines() == [str(state), str(memory)]
