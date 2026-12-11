# Interaction v0.12.0: R4 checkpoint and gate audit

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Base and GitHub main checked: d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate.

## Implemented and verified

- Durable owner/request identity in existing operation recovery journal; atomically reserve under existing interprocess lock, preserve completed identity across compaction, reject duplicates after restart and concurrent reservation. Strict journal scan, fail closed on corruption or capacity exhaustion (4096 retained identities). No second ledger.
- Browser and native UIA mutations use the durable identity. Existing UIA dispatch checkpoint retained. Same-generation dead process detection and owner-scoped durable metadata lookup. Real independent Chromium subprocess replay test proves one HTTP effect across two runtimes, not exactly-once external delivery.
- Browser clear, toggle with explicit desired boolean, select, double/right click, hover, focus and checked/focused verification. Reject unsupported role before dispatch. Real browser fixture with eight independent events. Windows clear verified by saving an empty file with independent bytes oracle.
- Existing R2/R3 code retained. No raw desktop input, remote mutation or self-approval enabled.

## Validation

- Full local Windows Python 3.12.8 suite with CP_RUN_NATIVE_INTERACTION=1: 3421 passed, 44 skipped, 0 failed/error, 817.30s, exit 0. JUnit .agent_state/r4-full.xml; job ad2f1f4827e64aadadaca753dc58381e. Skips are POSIX-specific, unavailable links/symlinks and optional local HTML/CSS provider. Not cross-platform CI.
- Ruff pass; Mypy 417 files pass; Complexity Budget 34 existing high-complexity functions, zero regressions; git diff --check pass.
- Correction to R3 and early R4 mode labels: tests/conftest.py clears MCP_* / COMPUTER PILOT environment settings before tests. Setting MCP_NATIVE_BACKEND=python at shell entry does not prove Python-only mode. Full run was default/test-controlled mode, not a separately verified forced Python-only or Rust-enabled matrix.
- Built existing native wheel in clean sync-d645328 comparison tree with isolated Rust 1.100.1, Maturin 1.16.0 and locked dependencies. Official Rustup and Maturin downloads SHA256-checked; initial pip TLS failure resolved via official PyPI JSON and digest-checked wheel. No TLS bypass, global PATH modification or live installation. Cargo tests 3 passed; native.verify opt-in true, 1108 span and 23405 depth parity cases. Wheel SHA256 5431a397e841811ec4d65bbc463a2fa830d25357f6c50e28604ede98973ceef5. Existing kernels only, microbenchmarks ran concurrently with full pytest, not isolated product acceptance. Native evidence copied as native-verify-r4.json; original stored in comparison worktree.
- Full test and source hashes in checkpoint-r4.json. Formal acceptance manifest remains 60 not_run cases (20 browser, 20 desktop, 10 cross-app, 10 safety), 180 required independent trials. Do not equate development tests to this manifest.

## Gate audit against R2 implementation and Rust acceleration plans

| Phase | Status | Open gate |
|---|---|---|
| P00 | Partial | End-to-end profiling, COM/FFI cost, process-tree RSS, baseline workloads |
| P01 | Partial | Mutation transport/policy integration, durable plan parity |
| P02 | Partial | Native discovery/focus/window management, shared physical resource admission, interactive session guards |
| P03 | Partial | Real labelled locator corpus, complete scoped AX/tree/ancestry, pagination/delta |
| P04 | Partial | Full supported action matrix, UIA patterns, navigation/dialog/frame/shadow/transfer, raw-input guard, COM watchdog, real app tests |
| P05 | Partial | Stable secret-safe action digest across runtimes, same-key prior receipt return, complete dispatch-stage/receipt mapping, policy/router/claims, reconciliation, Workflow integration, crash-after-effect and old-writer compatibility |
| P06 | Open | Real visual provider and guarded browser/desktop acceptance; depends on P05 |
| P07 | Open | UI memory, recipe, delta and measured context reduction; depends on P05 |
| P08 | Partial prototype | Durable task runner, actual planner/provider, resume/reconnect, real app and ChatGPT acceptance |
| P09 | Open | All earlier gates, 180 trials, full CI, 1/24/72h continuous soak, independent audit, distribution and release |

N00/N01/N03 remain partial; N04/N06/N07/N09 remain open. No new Rust interaction kernels: require measured hotspot and parity first. Existing build/parity is not native release acceptance. Durable duplicate protection is fail-closed, does not yet compare persistent payload digest or return an old ActionReceipt on replay, and the 4096 limit requires retention design. Mixed old/new writers are not supported. No stable release assertion; no commits, push, merge, publish, or active-service restart. Do not move open gates to v0.13.
