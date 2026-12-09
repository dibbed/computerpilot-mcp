# Interaction v0.12.0: R5 checkpoint

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Local HEAD and GitHub main: d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate.

## Changes retained

- Explicit test-only CP_TEST_NATIVE_BACKEND selector survives pytest runtime isolation. Fresh-process preflight invokes existing loader and checks selected mode, including strict Rust failure when unavailable. Production MCP runtime configuration and resource capability remain isolated. CI strict Rust selection updated. Tests can still intentionally override backend for negative cases.
- Durable v2 request correlation in existing operation journal: protected per-journal key (DPAPI current user on Windows; private owner-only file on POSIX), bounded HMAC of exact action data, reject changed payload, retain verified receipt with elapsed time, strict browser dispatch checkpoint, preserve through compaction. No second operation ledger. Missing or changed key fails closed. Legacy v1 records cannot produce exact v2 replay.
- Startup recovery checks actual prior writer identity rather than treating a different runtime name as proof of death. A prepared-only crash is distinct from a possibly dispatched crash.
- Real independent Chromium HTTP oracle: exact verified replay in another process returns the original receipt; same request ID with a different target is rejected. Additional fault-injection case: actual HTTP effect, injected failure of both terminal journal writes, owned browser cleanup, process exit and restart, uncertain receipt and no duplicate effect. This is not a hard browser kill; abrupt process exit at journal stages tested separately.
- Legacy physical input and semantic UIA share the existing WorkflowStore resource claims. Input release failures quarantine the claim using existing resource machinery. This does not isolate arbitrary host applications, human input, clipboard, or focus outside the current guard.

## Detected regression and rollback

Experimental desktop Toggle/Select/Expand implementation produced two verified checkbox effects, then incomplete list-item runtime identity and COM RPC_E_DISCONNECTED/access violation (Windows exit 3221225477). Exception-cleanup attempt did not resolve process crash. Reverted only the experimental pattern and cleanup patches, preserved R5 durable identity and shared admission. Diagnostic fixture, test, patch and logs retained under .agent_state, not counted as passed tests. Existing UIA click/fill/clear path revalidated. Need a proper owned COM worker/watchdog and compatible fixture before claiming new patterns. Do not weaken target identity or suppress crashes.

## Verification

- Same targeted suite (all test_interaction*.py plus recovery journal/reconciliation, desktop UIA, browser manager and native acceleration), real native interaction enabled:
  - CP_TEST_NATIVE_BACKEND=python: 377 passed, 0 skipped/failures/errors, 37.45s.
  - CP_TEST_NATIVE_BACKEND=rust, existing verified wheel: 377 passed, 0 skipped/failures/errors, 37.33s.
- Preflight confirmed selected backend in each run. These are development correctness tests, not a full matrix or performance benchmark.
- Ruff pass; Mypy 422 files pass; complexity budget 34 existing high-complexity functions, zero regressions; git diff --check pass.
- Source hashes (50 files), JUnit hashes and manifest inventory: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r5.json.
- Prior R4 full-suite result is historical and does not establish full-suite success for R5.
- Formal manifest: all 60 cases remain not_run, 180 independent trials required. No threshold changes, no fictional acceptance evidence.

## Gate audit

| Phase | Status | Open |
|---|---|---|
| P00 | Partial | Full end-to-end profiling, COM/FFI cost, process-tree RSS and complete baseline |
| P01 | Partial | Policy/transport integration and durable plan parity |
| P02 | Partial, progressed | Discovery/focus/window management, clipboard, session guards, full claim/lease validation |
| P03 | Partial | Scoped AX/tree/ancestry, pagination/delta, real labeled locator corpus |
| P04 | Partial | Remaining browser actions and UIA patterns, COM watchdog, guarded raw input, application acceptance |
| P05 | Partial, progressed | Router/policy/Workflow integration, remaining receipt states, reconciliation, retention, mixed writer compatibility, remaining fault cases |
| P06 | Open | Real visual provider and guarded acceptance for both backends; P05 dependency |
| P07 | Open | UI memory, recipe, context delta and measured reduction; P05 dependency |
| P08 | Partial prototype | Durable task runner, authorized planner, resume, real apps and ChatGPT acceptance |
| P09 | Open | All earlier gates, 180 trials, full exact-SHA CI, continuous 1/24/72h soak, independent audit, distribution and release |

N00/N01/N03 remain partial; N04/N06/N07/N09 open. Existing native kernels tested, no new acceleration kernel justified by product profiling. No release, commit, push, merge, or active-service restart. Do not deploy mixed old/new recovery writers; key sidecar backup/restore and migration need validation.
