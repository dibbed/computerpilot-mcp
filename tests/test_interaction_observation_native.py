"""Native interaction observation privacy regressions for hidden ancestor trees."""

from __future__ import annotations

import asyncio
import os

import pytest

from tools.browser.manager import BrowserManager
from tools.browser.semantics import build_snapshot


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_masked_observation_omits_hidden_and_editable_ancestor_content() -> None:
    async def run() -> None:
        manager = BrowserManager()
        await manager.start_lifespan()
        try:
            await manager.open("fixture", "about:blank", browser_name="chromium", headless=True,
                               timeout_ms=1000, wait_until="load")
            async with manager.session("fixture"):
                page = manager.page("fixture")
                await page.set_content("""
                    <h1>Public heading</h1>
                    <div role="group"><span aria-hidden="true">hidden-parent-content-secret</span>More public</div>
                    <div aria-hidden="true"><button>hidden-ancestor-secret</button></div>
                    <div role="textbox"><button>editable-ancestor-secret</button></div>
                    <div role="group"><span style="display:none">css-hidden-secret</span>
                    <textarea>editable-secret</textarea>Visible text</div>
                """)
                observed = await build_snapshot(page, generation=1, page_id="fixture", max_nodes=100,
                                                max_text_chars=64000, mask_editable=True)
                assert not observed["truncated"]
                assert any(node["name"] == "Public heading" for node in observed["nodes"])
                assert not any("hidden-parent-content-secret" in str(node) for node in observed["nodes"])
                assert not any("hidden-ancestor-secret" in str(node) for node in observed["nodes"])
                assert not any("editable-ancestor-secret" in str(node) for node in observed["nodes"])
                assert not any("css-hidden-secret" in str(node) for node in observed["nodes"])
                assert not any("editable-secret" in str(node) for node in observed["nodes"])
        finally:
            await manager.stop_lifespan()

    asyncio.run(run())
