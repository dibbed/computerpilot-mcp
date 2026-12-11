# Interaction v0.12.0: R7 checkpoint

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Local HEAD and GitHub main (rechecked): d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate.

## Implemented and exercised

- P05: Exact native action binding to existing WorkflowStore/DAG, journal-backed protected HMAC, opaque persisted definition, local approval required, actual capability admission, receipt postcondition and separate cleanup quarantine/reconciliation. Chromium and WPF native workflow effects independently verified. Real cancellation before dispatch and after HTTP effect produces stable durable receipts without replay.
- P03/P07: Lossless snapshot delta with exact owner/surface/base digest, revision, order and full refresh fallback; no target authority. On a real Chromium fixture with 120 stable controls, 30 verified changes, both forced modes serialized 907775 full bytes versus 118046 delta bytes (86.996% reduction). This is JSON bytes, not model tokens, performance speedup or formal trials.
- P06: Real local WinRT en-US OCR, bounded scoped browser CSS viewport and owned HWND client capture, DPI awareness, mask/crop, typed candidates and independent real canvas/custom control OCR tests on both backends. Confidence unavailable from WinRT; candidate dispatch_allowed is false. No coordinate action, calibrated holdout, arbitrary secret redaction, or remote provider exposure.
- P07: Local explicit opt-in UI memory, owner-keyed HMAC structural hints, app/version scope supplied by trusted caller, TTL/LRU/delete/export, fresh observation uniqueness, no raw UI values or approvals. Versioned immutable recipe contract with input slots and static dry-run; Chromium recipe execution requires fresh approval. Desktop recipe variants, capture consent, recipe storage/recording and full app profile revalidation remain open.
- P08: Bounded ordered task DAG with up to 16 separately prepared surfaces and exact request bindings, idempotency, owner-scoped status/cancel, no retries. Real WPF + Chromium two-action workflow and duplicate replay tested. Not a general dynamic goal runner; no automatic restart of stale targets, model planner, client-reconnect acceptance, durable dynamic same-surface plan, or production remote admission.
- Design decision: staged independent read-only Vision and memory/recipe contracts while P05 acceptance is open; visual input and remote task effects remain disabled. No new ledger, DB, scheduler or native kernel.

## Verification and unresolved failures

Expanded matrix: all interaction tests, recovery, desktop/browser, registry, native acceleration and workflow tests.
- Python: 753 passed, 1 skipped, 0 failures, 255.25s.
- Rust: 747 passed, 1 skipped, 6 failures, 247.04s.
- Skip: directory links unavailable (workflow retention).
- Rust failures: WPF toggle/select/expand/collapse, UIA crash-after-effect, desktop workflow, cross-app task, WinForms observation/action and cross-app plan. WPF fixture recorded unexpected toggle:True then toggle:False with one correlated dispatch intent; verification remained uncertain. Cause is not established; not attributed to the Rust kernel or physical input without evidence.
- Fresh isolated reproduction: WPF test passed under Python and under Rust using only the verified wheel on PYTHONPATH. All six failed Windows cases passed together (6 passed, 61.67s) in fresh isolated Rust fixtures. No action replay against failed instances. Retain original failures as release blockers until reproducibility and cause are resolved.
- Complexity guard regression (WorkflowExecutor.execute 28 vs 27) fixed by extracting adapter check. After this refactor, focused workflow/reconciliation tests: 9 passed in Python, 9 passed in Rust. Full expanded matrix was not rerun on refactored source; pre-refactor hash preserved.
- Ruff pass; Mypy 443 files pass; complexity budget 34 existing high-complexity functions, zero regressions; git diff --check pass (CRLF normalization warnings only). main.py --check: default 158, preview 165, unique tool names.
- Evidence: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r7.json (76 source hashes, JUnit hashes and failure names), context-r7-python.json and context-r7-rust.json (30 samples each). Matrix job 9c0b9f70bbb743dba099769cb856c342 failed; isolated recheck d47fe8db769b4eb0b0dccf44b5e7051d completed exit 0.
- Full repository suite and exact clean SHA CI not run. Formal manifest remains unchanged: all 60 cases not_run, 180 independent trials outstanding.

## Remaining release gates

| Phase | Status | Open |
|---|---|---|
| P00 | Partial | Complete baseline, COM/FFI cost, CPU/RSS and real performance |
| P01 | Partial | Production approval channel, durable plan and transport parity |
| P02 | Partial | Complete discovery/focus/clipboard/physical input, interference and session ownership |
| P03 | Partial | Complete normalized ancestry, pagination, nested frame scope and real labeled corpus |
| P04 | Partial | Remaining browser/desktop verbs, app coverage, Windows instability and raw input guards |
| P05 | Partial | Full receipt/verifier states, full fault matrix, retention/mixed writers, stable admission and reconciliation |
| P06 | Partial | Actual guarded visual effects in browser and desktop, holdout/geometry/calibration/privacy and profiling |
| P07 | Partial | Desktop recipe, persistent recipe lifecycle/consent, bounded loops, profiles, full task context/token evidence |
| P08 | Partial | Dynamic typed TaskRunner with checkpoint/resume and real planner, Notepad/Telegram/ChatGPT actual acceptance |
| P09 | Open | All gates, 180 independent trials, exact SHA CI, real 1/24/72h continuous soak, independent audit, distribution |

N00/N01/N03/N04/N06/N07/N09 remain open in whole or part. No new Rust kernel justified by measured product hotspot. No release, commit, push, merge, or active-service restart. Do not deploy mixed old/new recovery writers. All gates remain assigned to v0.12.0.
