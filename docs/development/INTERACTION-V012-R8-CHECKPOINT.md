# Interaction v0.12.0: R8 checkpoint

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Local HEAD and GitHub main (rechecked): d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate.

## Implemented and exercised

- P05: Authenticated WorkflowStore receipt evidence now recovers a provably dead correlated writer under the existing strict journal lock, using the same routine as exact replay. Forged binding cannot trigger recovery; live writer not settled. Actual subprocess death before/after dispatch checkpoint tested red-to-green (20 related tests passed).
- P03/P04: Wrapped native select's masked DOM label could differ from Playwright's accessible name. Added exact unique structural ID/role fallback only after a complete fresh normalized snapshot matches the original node; revalidate before dispatch. Real browser select and changed-label rejection tested. No fuzzy targeting or bypass.
- P08: Dynamic local plan dispatch through existing WorkflowStore for each resolved effect, including same-surface steps and prior read output. Exact receipt checked, uncertain workflow stops interpreter, unused exact approval revoked, fabricated dispatcher result rejected. Per-effect durable workflow IDs, not a durable parent or auto-resume.
- P07: Real WPF two-step toggle recipe through the dynamic workflow path, independent exact event file. P08 host GoalSpec/GoalPlanner with bounded JSON recipe revision proposal, exact authorized catalog, owner/surface/step/deadline validation; provider sees no runtime slot values or native capability. Actual deterministic host planner ("run choice v1") executed the WPF recipe. This is limited recipe selection, not a free-text general model planner or isolated external provider worker.
- P04/P08: Classic real Windows Notepad launched on a disposable owned file; semantic UIA edit verified. Independent file bytes remained unchanged; Save is not implemented. File menu Expand pattern exists, but menu descendants did not expose Save in the bound tree. No physical input workaround or unrelated window interaction.
- P09 development acceptance runner: 16 frozen manifest case IDs (10 browser, 6 security), three reset trials per mode, dedicated HTTP server/context/journal and independent effect oracle, cleanup, source fingerprint, snapshot bytes, wall time, parent CPU and sampled tree RSS. 48/48 Python, 48/48 Rust, no skips/errors, identical source fingerprint during trials. Initial select failure fixed and rerun. Raw evidence preserved. Trials occurred before subsequent dynamic plan/goal edits; not a clean release candidate, no formal manifest pass or 180-trial claim.

## Fresh verification

- Expanded targeted final regression (all interaction tests except the separate acceptance trials, plus recovery, workflow reconciliation, browser/desktop, registry and native checks): Python 435 passed, 137.94s; Rust 435 passed, 137.04s; zero skips/failures/errors in both. Explicit backend preflights; Rust uses isolated existing wheel. Native UIA subprocesses remain independently guarded, not new Rust acquisition.
- R7 six historical Windows failures did not recur; root cause remains unestablished. Do not equate this successful rerun with a proof of elimination.
- Ruff pass; Mypy 448 files pass; complexity budget 34 existing high-complexity functions, zero regressions; git diff --check pass (CRLF normalization warnings only). Default/preview catalogue 158/165 unique names, version 0.11.0.
- Development checks observed initial select mismatch, expected failing crash tests, lint line length and Mypy test namespace issue; corrected, final focused checks pass. No full repository suite, clean candidate CI or full acceptance run in R8.
- Evidence: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r8.json (81 source hashes), acceptance-development-r8-python.json, acceptance-development-r8-rust.json. Jobs 27255bb722bc45319cc7255a137bf67e and d86bac8698a744fc8c1d1f590e982ec2 completed exit 0.
- Formal manifest unchanged: 60 cases not_run, 180 required independent trials on release candidate outstanding.

## Remaining release gates

| Phase | Status | Open |
|---|---|---|
| P00 | Partial | Complete matched baseline, COM/FFI cost, CPU/RSS and product performance |
| P01 | Partial | Production approval channel, durable plan and transport parity |
| P02 | Partial | Full discovery/focus/clipboard/physical input, interference/session ownership |
| P03 | Partial | Complete ancestry, pagination, nested frames, real labeled corpus |
| P04 | Partial | Remaining browser/desktop verbs, Notepad save, raw input safety, real app coverage and historical Windows failure cause |
| P05 | Partial | Full state/fault matrix, retention/mixed-version writers, stable admission and reconciliation |
| P06 | Partial | Guarded visual actions on browser/desktop, independent holdout, DPI/geometry/calibration/privacy and profiling; not enabled before P05 exit |
| P07 | Partial | Persistent recipe lifecycle/consent, bounded loops, profiles, complete task context/token evidence |
| P08 | Partial | Durable dynamic parent TaskRunner, pause/resume/reconnect, general authorized model planner, real Notepad save/Telegram/ChatGPT acceptance |
| P09 | Partial development evidence only | All previous exits, formal 180 trials, exact SHA CI, actual 1/24/72h soak, independent audit, distribution |

N00/N01/N03/N04/N06/N07/N09 remain open in whole or part. No new Rust kernel justified by measured product hotspot. No commit, push, merge, production upgrade/restart, or stable release. All gates remain assigned to v0.12.0.
