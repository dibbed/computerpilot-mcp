# Interaction v0.12 R9 checkpoint — 2026-12-09

Development checkpoint, not a release or completion certificate.
Base: d645328933d242de3f3b6a22bd07224273eb32ba; branch feat/unified-interaction-v012; uncommitted isolated worktree.

## Delivered

- P03: nested named iframe paths (up to four levels), ancestor-by-ancestor origin, identity, visibility and uniqueness validation. Real browser tests include changed ancestor URL and hidden ancestor denial; no arbitrary foreign or hidden frame admission.
- P07: owner-scoped opt-in recipe catalog, immutable revisions, explicit consent, integrity protection, revocation, export and deletion, reviewed schema version, live app profile checks before and after fresh approval. Real browser and owned Windows app close/reopen tests. Browser origin and owned executable identity bound; automatic version discovery and consent-based recording not delivered.
- P05/P08: dynamic typed read/action plan stored as one task in existing WorkflowStore; per-operation intent, approval, existing resource admission, exact durable receipt reconciliation; bounded sequential execution (16 steps), pause at step boundary, resume in same live engine epoch, cancel, deadline, prior-read output digest checks. No independent scheduler or database. No plaintext outputs or approvals in persistent state.
- Real six-step browser/WinForms/browser transfer test, with paused read mutation rejection and restored source continuation. Three-click resume test; denied approval, uncertain effect, cancellation and closed surface tests. Unknown effects are not replayed.
- Local task API only; restart/rebind continuation is not implemented. Persistent status does not establish a new live surface binding.

## Verification

Expanded matrix job e16d1b46c9304c9cb7f6146d0eb55102: succeeded, exit 0.
Python 829 passed, 1 skipped, 0 failures/errors (323.456 JUnit seconds).
Rust-selected backend 829 passed, 1 skipped, 0 failures/errors (324.141 JUnit seconds).
Both skipped tests are the linked-state-parent retention case because directory links are unavailable. Backend selection does not imply Rust ownership of UIA.
Ruff, mypy (456 files), complexity budget (zero regressions) and git diff --check pass. Catalog: 158 default / 165 preview tools.
Earlier red nested-frame validation, lint/type and complexity regressions were addressed. Earlier intermittent Windows failures did not recur; root cause remains unestablished.
96 development trial records (48 per backend), not formal acceptance. Evidence and 89 changed source-file hashes: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r9.json.

## Remaining gates

P00–P09 are not certified complete. Retain the original R2 criteria and dependencies; no scope is deferred to v0.13.
Outstanding work includes complete real baseline/profile and labelled locator corpus, remaining native/input/vision operations, complete approval and transport lifecycle, recovery across restart with safe rebind, recipe recording/loops and automatic app version detection, general planner and actual ChatGPT/Telegram acceptance, full suite and exact candidate cross-platform CI, independent audit and release checks.
Formal manifest still has 60 not_run cases, 180 required trials. Continuous 1/24/72-hour soaks not completed. No new Rust kernel without measured justification.
No commit, push, production upgrade, service restart or release was performed.
