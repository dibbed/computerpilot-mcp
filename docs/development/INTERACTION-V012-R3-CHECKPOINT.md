# Interaction v0.12.0: R3 development checkpoint

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Base: d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate. R2 evidence remains intact.

## Changes verified

- Local typed JSON CLI using existing native engine, bounded input, scoped aliases, explicit desktop opt-in and interactive approval for mutation. Real Chromium CLI read without starting/importing MCP. Interactive mutation approval not tested end-to-end.
- Opt-in MCP_INTERACTION_PREVIEW for authenticated full-profile owner: interaction_open, interaction_observe, interaction_find, interaction_close. Existing BrowserManager/lifecycle reused. No desktop, mutation, durable runner or remote self-approval. SDK dispatch tested; no live ChatGPT acceptance.
- Owner-bound same-origin browser tab discovery/selection; stale snapshot and prepared-target invalidation, bounded tab list, native popup test with independent fixture request evidence. Logical selection, not OS foreground focus.
- Mask hidden/aria-hidden/inert and editable ancestor content in snapshots, including hidden descendants of visible groups. Validate observed origin after acquisition and revalidate action target before dispatch. Not a comprehensive privacy audit.
- Windows native thread cancellation drains attach verification, observe and prepare before releasing guard. No hung-COM watchdog or restart-durable recovery.
- Fixed type-checking issues and extracted helpers to preserve existing complexity limits.

## Validation

- 29 selected test modules: 438 passed, 2 skipped, 0 failed, 36.93s. CP_RUN_NATIVE_INTERACTION=1, MCP_NATIVE_BACKEND=python.
- Skips: POSIX mode-bit credential checks; symlink creation unavailable.
- Ruff entire repository: pass. Mypy core tools scripts tests main.py pypi_entrypoint.py: 414 source files, pass.
- Complexity Budget: 34 existing high-complexity functions, 0 regressions. git diff --check: pass.
- Same-environment default catalogue: base and candidate 158 tools, identical SHA256 f063565883b2af58c42f6f0968a7eb255ddfbe1566dd1f73509e9f88e74126f8. Preview 162 tools (four new names).
- Rust compiler, cargo and maturin unavailable in checked Windows environment. No newly built/enabled Rust interaction kernel; R2 microbenchmarks are not product acceptance.

## Remaining phase gates

| Phase | Status | Open gate |
|---|---|---|
| P00 | Partial | End-to-end profiling, COM/FFI cost, process-tree RSS, baseline workloads |
| P01 | Partial | Mutation transport integration, policy/ledger bridge and Python/CLI/MCP plan parity |
| P02 | Partial | Native discovery, focus/window management, shared physical resource admission |
| P03 | Partial | Real labelled locator corpus, complete scoped AX/tree/ancestry and pagination/delta |
| P04 | Partial | Full supported action matrix, verified raw-input safeguards and COM watchdog |
| P05 | Partial | Durable operation identity, restart reconciliation and recovery, existing workflow integration |
| P06 | Open | Real visual provider and guarded browser/desktop acceptance |
| P07 | Open | UI memory, recipe, delta and measured context reduction |
| P08 | Partial prototype | Durable task runner, provider, restart/client reconnect, real app and ChatGPT acceptance |
| P09 | Open | Earlier gates, 180 trials, full CI, 1/24/72h soak, independent audit, distribution and release |

N00: partial; N01: partial, existing loader only; N03: partial, Python reference/profiling only; N04/N06/N07/N09: open. Rust migration remains conditional on measured parity and real workload gains. Do not mark dependent gates complete or move requirements to 0.13.

No commits, pushes, merges, releases or active-service restarts in R3. No stable version assertion.
