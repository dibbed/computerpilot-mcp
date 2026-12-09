"""Explicit test backend selection must not restore live runtime authority."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("requested,expected", [("python", "python"), ("rust", "rust"), ("auto", "auto"), ("", None)])
def test_conftest_preserves_only_explicit_test_backend(requested: str, expected: str | None) -> None:
    env = dict(os.environ, CP_TEST_NATIVE_BACKEND=requested, MCP_NATIVE_BACKEND="unexpected-live-mode",
               MCP_RUNTIME_STATE_DIR="live-state-must-not-be-used", COMPUTERPILOT_INTERNAL_RESOURCE_CAPABILITY="live-token")
    code = """
import os, runpy, sys
runpy.run_path("tests/conftest.py")
assert os.getenv("MCP_NATIVE_BACKEND") == (sys.argv[1] or None)
assert os.environ["MCP_RUNTIME_STATE_DIR"] != "live-state-must-not-be-used"
assert "COMPUTERPILOT_INTERNAL_RESOURCE_CAPABILITY" not in os.environ
"""
    result = subprocess.run([sys.executable, "-c", code, expected or ""], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_invalid_test_backend_fails_closed() -> None:
    env = dict(os.environ, CP_TEST_NATIVE_BACKEND="invalid")
    result = subprocess.run([sys.executable, "-c", 'import runpy;runpy.run_path("tests/conftest.py")'],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "CP_TEST_NATIVE_BACKEND" in result.stderr
