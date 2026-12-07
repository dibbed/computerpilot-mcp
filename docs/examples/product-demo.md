# Reproducible product workflows

Run from the source checkout with runtime dependencies installed:

    python -m scripts.product_demo --browser --output .agent_state/maturity-evidence/demo-new.json

This starts a real disposable MCP stdio server with synthetic fixtures and isolated state. It exercises coding (create, read, guarded replacement, execution/assertion), Word (create, hash-guarded edit, read and independent DOCX validation), durable jobs (repeat idempotency key and verify one effect), and optional browser (local synthetic page, fill, click, extract, close). Browser requires installed Playwright and browser dependencies.

Observed on Windows: coding, document, durable and browser passed repeatedly. Optional --desktop starts an owned synthetic Tk window and matches exact title and PID using UIA. The original attempt failed because the venv redirector PID differed from the interpreter PID; a separate process probe confirmed that distinction. Launching the base interpreter directly made the exact-PID window-discovery case pass. No desktop mutation was performed; process cleanup is in finally. This is native Windows discovery evidence, not comprehensive desktop acceptance. Linux desktop automation is not advertised. No macOS claim.

Raw reports: .agent_state/maturity-evidence/product-demo.json (first attempt if present) and product-demo-rerun.json (prior failure); product-demo-base-pid.json records the successful five-domain run. A failed enabled workflow makes the command fail. This is executable demonstration evidence, not a promotional video.
