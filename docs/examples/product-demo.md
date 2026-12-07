# Reproducible product workflows

Run from the source checkout with runtime dependencies installed:

    python -m scripts.product_demo --browser --output .agent_state/maturity-evidence/demo-new.json

This starts a real disposable MCP stdio server with synthetic fixtures and isolated state. It exercises coding (create, read, guarded replacement, execution/assertion), Word (create, hash-guarded edit, read and independent DOCX validation), durable jobs (repeat idempotency key and verify one effect), and optional browser (local synthetic page, fill, click, extract, close). Browser requires installed Playwright and browser dependencies.

Observed on Windows: coding, document, durable and browser passed twice. Optional --desktop starts an owned synthetic Tk window and matches exact title and PID using UIA. Desktop did not pass: after correcting the listing-envelope assumption, UIA did not find the synthetic window. No desktop mutation was performed; process cleanup is in finally. Run that gate in an interactive Windows session; do not infer the reason from this evidence. Linux desktop automation is not advertised. No macOS claim.

Raw reports: .agent_state/maturity-evidence/product-demo.json (first attempt if present) and product-demo-rerun.json. A failed enabled workflow makes the command fail. This is executable demonstration evidence, not a promotional video.
