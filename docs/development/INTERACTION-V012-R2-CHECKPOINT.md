# Unified interaction v0.12 R2 development checkpoint

Status: partial implementation, not release-ready. Worktree feat/unified-interaction-v012; base d645328933d242de3f3b6a22bd07224273eb32ba. No production service restart, commit, push or release performed.

## Implemented and exercised
- Typed local native engine, owner-scoped surface identity, exact action approval and live duplicate receipts.
- Shutdown draining, scoped browser cleanup, concurrent duplicate handling and retained receipts on cleanup error.
- Editable-subtree masking including parent-derived text, bounded observed reads, exact locator matching and 200 synthetic labelled cases.
- Uncertain-effect mutation blocking on the same live surface and draining native work during repeated cancellation.
- Owned Windows executable launch via existing Job Object ownership, verified window identity, close owned process.
- Local typed plan interpreter, explicit per-action approval, bounded steps, preceding read-output references, stop on unverified effect.
- Real six-step Chromium/WinForms round trip with four action receipts, independent output file, one POST and owned process cleanup, without outbound MCP or LLM.
- Paired synthetic profiling (30 repetitions), existing Rust release wheel verified by SHA-256 and loaded in isolated target. Python exact matching optimized before proposing a Rust interaction kernel.

## Verification
Ruff whole repository: exit 0. Mypy core and tools: 148 files, exit 0.
Focused suite: 335 passed, 19 files, 18.36 seconds, CP_RUN_NATIVE_INTERACTION=1 and MCP_NATIVE_BACKEND=python.
Evidence: docs/benchmarks/evidence/2026-12-09-interaction-baseline/profile-r2.json and checkpoint-r2.json.
Profiling and tests are local and are not substitutes for the full acceptance corpus.

## Open gates
- Complete end-to-end profiling, CPU/RSS process-tree measurements and real-world timing.
- CLI/MCP exposure, shared policy/admission, durable ledger and WorkflowStore recovery across restart.
- Window/tab discovery, focus guards, full accessibility tree, remaining verbs, physical input safety.
- Real locator corpus, vision/OCR provider, memory, recipes, delta observations and planner/task integration.
- Real ChatGPT/Telegram/Chrome/Notepad acceptance, full 180-task corpus, full CI, 1/24/72h soak and release.
- New Rust kernels require qualifying real measurements and parity. Windows cargo/rustc/maturin were unavailable; existing wheel measurements do not establish an interaction kernel speedup.
- Full security review remains open. Live receipts are not durable and cancellation draining is not a watchdog for a hung native call.

Do not mark any entire P/N phase complete solely on this checkpoint.
