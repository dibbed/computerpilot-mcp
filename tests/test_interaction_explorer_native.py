"""Real Explorer attachment qualification; requires separately provisioned test windows."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import ExplorerAttach, Locator
from core.interaction.native import native_engine
from tools.desktop.interaction_explorer import ROOT_MARKER, entry_identifier
from tools.desktop.interaction_window import window_state

SCOPE_FILE = os.getenv("CP_TEST_EXPLORER_SCOPE_FILE")


@pytest.mark.skipif(os.name != "nt" or not SCOPE_FILE, reason="Requires three separately provisioned real Explorer test windows")
@pytest.mark.parametrize("repeat", range(1, 4))
def test_real_reviewed_explorer_folder(repeat: int) -> None:
    assert SCOPE_FILE
    # Operator supplies only exact test roots and HWND generations. Never
    # launch, navigate, enumerate contents of, or close a personal window.
    raw = Path(SCOPE_FILE).read_bytes()
    assert len(raw) <= 32768
    values = json.loads(raw)
    assert isinstance(values, list) and len(values) == 3
    scopes = [ExplorerAttach.model_validate_json(json.dumps(item)) for item in values]
    assert len({scope.window.handle for scope in scopes}) == len({scope.test_root for scope in scopes}) == 3
    exercise_reviewed_explorer(scopes[repeat - 1], repeat)


def exercise_reviewed_explorer(scope: ExplorerAttach, repeat: int) -> None:
    root = Path(scope.test_root)
    assert root.name.startswith("cp-explorer-fixture-") and root.resolve(strict=True) == root
    expected = f"cp-explorer-fixture-{repeat}.txt"
    decoy = f"cp-explorer-decoy-{repeat}.txt"
    assert {p.name for p in root.iterdir()} == {expected, decoy}
    contents = {expected: f"ComputerPilot Explorer fixture {repeat}".encode(),
                decoy: f"ComputerPilot Explorer decoy {repeat}".encode()}
    for name, value in contents.items():
        path = root / name
        assert path.is_file() and not path.is_symlink() and path.resolve(strict=True) == path
        assert path.stat().st_size == len(value) and path.read_bytes() == value

    async def exercise() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", scope)
            try:
                observation = await engine.observe("fixture", ref)
                assert not observation.truncated
                assert {node.text for node in observation.nodes if node.role == "listitem"} == set(contents)
                loc = Locator(role="listitem", identifier=entry_identifier(expected))
                node = await engine.read_observed("fixture", ref, observation.snapshot_id, loc)
                assert node.text == expected and node.provenance == "shell"
                assert len(await engine.profile_identity("fixture", ref)) == 64
                assert await engine.check_profile_context("fixture", ref, Expectation(
                    locator=Locator(role="text", identifier=ROOT_MARKER),
                    property="name", equals="Reviewed Explorer test folder"))
                target = await engine.find("fixture", ref, observation.snapshot_id, loc)
                request = ActionRequest(request_id="1" * 32, target=target, verb="click",
                                        expected=Expectation(locator=loc, property="name", equals="unexpected"))
                with pytest.raises(ToolError, match="not prepared"):
                    await engine.approve("fixture", request)
            finally:
                assert await engine.close("fixture", ref)
                assert not engine.has_live_surface(ref)
            # Non-owning cleanup must not close the operator's test HWND.
            assert window_state(scope.window) in {"normal", "maximized"}
            assert {p.name for p in root.iterdir()} == set(contents)
            assert all((root / name).read_bytes() == value for name, value in contents.items())

    asyncio.run(exercise())
