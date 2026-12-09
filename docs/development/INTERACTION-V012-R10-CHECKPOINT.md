# Interaction v0.12 development checkpoint R10

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Base: d645328933d242de3f3b6a22bd07224273eb32ba
Status: uncommitted development candidate; not a release or formal acceptance.

## Implemented and exercised

- Owned Windows UIA ScrollItem ScrollIntoView, including structural offscreen preparation restricted to scroll only, exact target identity, and a verified viewport predicate.
- Semantic Focus with foreground ownership checks before and throughout dispatch/verification. Background denial was verified; foreground success could not be exercised on this host without stealing focus.
- Explicit bounded structural ancestry for DOM and UIA; exact ancestor matching and live revalidation; strict UIA acquisition fails closed on incomplete traversal. No fuzzy authorization.
- 100 labeled controls acquired from a real Chromium fixture and 100 from a real WPF fixture, including duplicate identifiers, Unicode and disabled state. Correct native effects checked independently; moved DOM target rejected. Synthetic fixture content, not a third-party application corpus.
- Explicit reviewed profile-bound task rebind across independent Python processes using existing WorkflowStore, recovery journal, claims and fresh approval. Verified prior receipts and current predicates, then continued only the pending suffix. Real Chromium and WPF tests and a change-between-review-and-admission rejection passed.
- Rebind is deliberately restricted to settled contiguous prefixes; it is not automatic recovery of arbitrary crashed/in-flight effects. It requires reviewed profiles, unchanged prior predicates and read-output evidence. No automatic replay of ambiguous actions.

## Verification

Expanded interaction/recovery/workflow/native/registry/resource regression:
- Python: 836 passed, 2 skipped, 0 failed (392.43 s).
- Rust-enabled: 836 passed, 2 skipped, 0 failed (394.90 s).
- Each backend skipped positive foreground Focus and directory-link cleanup because the environment did not satisfy their prerequisites.
- Ruff pass; Mypy 459 files pass; Complexity Budget 34 existing high-complexity functions, 0 regressions; git diff --check pass (line-ending warnings).
- Default tool catalogue 158, preview 165, no duplicate names.
- 48 development trials per backend, not formal release trials.
- Evidence: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r10.json and acceptance-development-r10-{python,rust}.json; 95 changed source-file hashes.

## Remaining release gates

P00/N00: matched full baseline, COM/FFI/profile and end-to-end hotspot data.
P01/N01: complete Python/CLI/MCP task transport parity and production approval lifecycle.
P02: actual positive foreground focus, app/window discovery and switch/minimize/restore, controlled raw input/clipboard and session/interference guards.
P03/N03: full tree, pagination, broader UI corpus (Qt/Electron, virtualized lists), native performance/parity or measured ADR.
P04/N04: browser navigation/history/dialog/drag/drop/upload/download; safe desktop keyboard/mouse/drag/dialog, actual Notepad save and Explorer, DPI/geometry/monitor validation.
P05: full crash/interference/retention/fault matrix and arbitrary in-flight ambiguity recovery policy. Do not equate reviewed settled-prefix rebind with all recovery.
P06/N06: actual safe visual effects, real provider and holdout acceptance; read-only grounding is not effect acceptance.
P07/N07: recipe capture/loops, real layout variants, reviewed/automatic version detection, complete context-token and performance gates.
P08: general model provider/planning and real authorized ChatGPT/Telegram task acceptance; client disconnect/reconnect, full cross-app acceptance.
P09/N09: all 180 independently reset formal trials remain not_run in the formal manifest; exact clean candidate cross-platform CI, security/inventory, true continuous 1/24/72-hour soak, independent audit, installation/build/publication/rollback evidence.
No new Rust kernel is claimed from this checkpoint; the existing backend was exercised. Production service, GitHub main and release version were not modified.
