from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

from mcp import Client

from core.registry import create_server


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("one\n", encoding="utf-8")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def _structured(result: Any) -> dict[str, Any]:
    assert result.is_error is not True
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def test_repository_scoped_git_mutations_respect_worktree_and_external_claims(tmp_path: Path, monkeypatch: Any) -> None:
    from dataclasses import replace

    import pytest

    from core import config
    from core.errors import ToolError
    from core.resource_claims import coordination_claim, managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore
    from tools.git.registry import _git_resource_claims

    a, b, sibling = (tmp_path / name for name in ("a", "b", "sibling"))
    a.mkdir()
    b.mkdir()
    _repo(a)
    _repo(b)
    _git(a, "worktree", "add", "--detach", str(sibling))
    (b / "a.txt").write_text("independent", encoding="utf-8")
    (sibling / "a.txt").write_text("blocked", encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path))
    authority = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    holder = _git_resource_claims(a, access="repository")
    with managed_resource_claims(holder, category="test.git", store=authority, timeout_sec=5):
        async def scenario() -> None:
            async with Client(create_server(), raise_exceptions=True) as client:
                args = {"path": str(b), "paths": ["a.txt"], "access": "repository", "admission_timeout_sec": 3}
                result = _structured(await client.call_tool("git_stage", args))
                assert result["ok"] and result["effective_access"] == "repository"
                result = _structured(await client.call_tool("git_commit", {
                    "path": str(b), "message": "parallel", "access": "repository", "admission_timeout_sec": 3,
                }))
                assert result["ok"]
                result = _structured(await client.call_tool("git_stage", {
                    **args, "path": str(sibling), "admission_timeout_sec": .15,
                }))
                assert result["error"] == "resource_admission_timeout"
                result = _structured(await client.call_tool("git_stage", {
                    **args, "access": "exclusive", "admission_timeout_sec": .15,
                }))
                assert result["error"] == "resource_admission_timeout"
        # This is a separate MCP caller, not an inherited nested capability.
        from core.resource_claims import _RESOURCE_CAPABILITY

        token = _RESOURCE_CAPABILITY.set(None)
        try:
            asyncio.run(scenario())
        finally:
            _RESOURCE_CAPABILITY.reset(token)
        with pytest.raises(ToolError, match="Timed out"):
            token = _RESOURCE_CAPABILITY.set(None)
            try:
                with managed_resource_claims(
                    (coordination_claim(), path_claim(a / ".git" / "index", "write")),
                    category="test.metadata", store=authority, timeout_sec=.1,
                ):
                    pytest.fail("Git metadata escaped its fence")
            finally:
                _RESOURCE_CAPABILITY.reset(token)
    assert _git(b, "log", "-1", "--format=%s") == "parallel"
    assert not _git(sibling, "diff", "--cached", "--name-only")


def test_operational_git_read_and_mutation_flow(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("two\n", encoding="utf-8")

    async def scenario() -> None:
        async with Client(create_server(), raise_exceptions=True) as client:
            changed = _structured(await client.call_tool("git_changed_files", {"path": str(repo)}))
            assert changed["items"][0]["path"] == "a.txt"
            diff = _structured(await client.call_tool("git_diff", {"path": str(repo)}))
            assert "-one" in diff["patch"] and "+two" in diff["patch"]
            _structured(await client.call_tool("git_stage", {"path": str(repo), "paths": ["a.txt"]}))
            committed = _structured(await client.call_tool("git_commit", {"path": str(repo), "message": "update value"}))
            assert committed["subject"] == "update value"
            branch = _structured(await client.call_tool("git_create_branch", {"path": str(repo), "name": "feature/test"}))
            assert branch["branch"] == "feature/test"
            branches = _structured(await client.call_tool("git_branch_list", {"path": str(repo)}))
            assert any(item["name"] == "feature/test" for item in branches["items"])
            (repo / "a.txt").write_text("dirty\n", encoding="utf-8")
            _structured(await client.call_tool("git_restore_file", {"path": str(repo), "source": "HEAD", "paths": ["a.txt"]}))
            assert (repo / "a.txt").read_text(encoding="utf-8") == "two\n"

    asyncio.run(scenario())


def test_git_safety_and_dirty_state_edges(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("staged\n", encoding="utf-8")
    (repo / "new.txt").write_text("new\n", encoding="utf-8")

    async def scenario() -> None:
        async with Client(create_server(), raise_exceptions=True) as client:
            rejected = _structured(await client.call_tool("git_diff", {"path": str(repo), "paths": ["--stat"]}))
            assert rejected["ok"] is False
            assert rejected["error"] == "invalid_git_pathspec"

            empty = _structured(await client.call_tool("git_commit", {"path": str(repo), "message": "empty"}))
            assert empty["ok"] is False
            assert empty["error"] == "empty_git_index"

            _structured(await client.call_tool("git_stage", {"path": str(repo), "paths": ["a.txt"]}))
            changed = _structured(await client.call_tool("git_status", {"path": str(repo)}))
            assert changed["staged"] == 1
            assert changed["untracked"] == 1

            collision = _structured(await client.call_tool("git_create_branch", {"path": str(repo), "name": "main"}))
            assert collision["ok"] is False
            assert collision["error"] == "git_failed"

    asyncio.run(scenario())
