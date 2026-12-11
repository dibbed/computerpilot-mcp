# Reproducible product workflows

Run from the source checkout with runtime dependencies installed:

    python -m scripts.product_demo --browser --output .agent_state/maturity-evidence/demo-new.json

This starts a real disposable MCP stdio server with synthetic fixtures and isolated state. It exercises coding (create, read, guarded replacement, execution/assertion), Word (create, hash-guarded edit, read and independent DOCX validation), durable jobs (repeat idempotency key and verify one effect), and optional browser (local synthetic page, fill, click, extract, close). Browser requires installed Playwright and browser dependencies.

Observed on Windows: coding, document, durable and browser passed repeatedly. Optional --desktop starts an owned synthetic Tk window and matches exact title and PID using UIA. The original attempt failed because the venv redirector PID differed from the interpreter PID; a separate process probe confirmed that distinction. Launching the base interpreter directly made the exact-PID window-discovery case pass. No desktop mutation was performed; process cleanup is in finally. This is native Windows discovery evidence, not comprehensive desktop acceptance. Linux desktop automation is not advertised. No macOS claim.

Raw reports: .agent_state/maturity-evidence/product-demo.json (first attempt if present) and product-demo-rerun.json (prior failure); product-demo-base-pid.json records the successful five-domain run. A failed enabled workflow makes the command fail. This is executable demonstration evidence, not a promotional video.
## Released v0.11.0: independent local reproduction (2026-12-08)

The published Windows/Linux MCPB was downloaded from the [v0.11.0 release](https://github.com/dibbed/computerpilot-mcp/releases/tag/v0.11.0). Its SHA-256 matched the published server.json and the embedded source commit was 144788c0b6691177ff2ecba8a25e5f542d57210c. A new locked environment using Windows and CPython 3.12.8 ran the bundled product demo: coding, DOCX and durable jobs passed. The browser and desktop options were skipped in that run; a separate browser capture passed with Chromium 159 and Playwright 1.65.3.

[Raw product-demo result](release-v0.11.0-demo-result.json) · [Final browser screenshot](../media/browser-verified-v0.11.0.png)

![Actual browser frames: open a synthetic page, fill its form and verify the submitted value](../media/browser-walkthrough-v0.11.0.gif)

The GIF contains three actual screenshots returned by the released runtime, resized for display; the page is a deliberately synthetic local fixture. No personal desktop, live account, external site or security-isolation claim is involved.

### Reproduce the release check

Download the MCPB, extract it as a ZIP archive to a fresh directory, and from that directory run:

```powershell
uv run --locked --no-dev python scripts/product_demo.py --output ../product-demo-result.json
uv pip install --python .venv/Scripts/python.exe "playwright>=1.55,<2"
.venv/Scripts/python.exe -m playwright install chromium
.venv/Scripts/python.exe <checkout>/docs/examples/capture_browser_demo.py --bundle . --output ../browser-evidence
```

On Linux use .venv/bin/python instead of .venv/Scripts/python.exe. The capture script starts a disposable full-profile stdio process with isolated state and a loopback-only fixture, asserts the extracted result, closes the browser and assembles the actual captured frames. The release check here was performed on Windows only; this is not independent user adoption or a performance benchmark.

## Registry listing and recorded browser workflow (2026-12-09)

[Official MCP Registry entry](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.dibbed%2Fcomputerpilot-mcp): the active v0.11.0 record was verified against the downloaded release server.json, including the MCPB SHA-256 digest.

[Download the browser workflow MP4](../media/browser-recording-v0.11.0.mp4). This 10-second recording assembles 41 actual screenshots captured through the released MCP server at measured intervals, as the synthetic loopback form is filled and submitted. The extracted text was asserted to contain `Verified: synthetic`. The output is silent, resized to 1000 × 562, and encoded at 25 fps; it is a sampled recording, not native 25 fps capture or a performance benchmark. The existing reproduction script above provides the same safe browser fixture and assertions.
