# Interaction v0.12 development checkpoint R14 (includes R12/R13)

Branch: feat/unified-interaction-v012
Base: d645328933d242de3f3b6a22bd07224273eb32ba
Status: uncommitted development candidate, NOT release accepted.

## Implemented and exercised
- R12: bounded snapshot queries; real authenticated HTTP MCP parity with trusted embedding-host approval; durable task pause/resume/status/cancel; exact browser dialogs, drag, verified transfer; actual owned classic Notepad Save; ancestor-aware context and browser version identity.
- R13: owned window minimize/restore; minimized snapshots remain truncated except exact root locator; strict correlated recovery handles; native exact HWND resolution instead of global UIA traversal. Earlier broad Python suite: 470 pass, 3 fail, 3 skip. All three failing desktop paths passed focused rechecks after exact HWND fix; the whole broad suite was not rerun.
- R14: bounded Win32 launch discovery before isolated UIA verification, no repeated global UIA polling.
- Local opt-in visual effect pilot: real Windows OCR, unique candidate, exact screenshot digest, geometry, hit test, approval and durable receipt. Browser restricted to root loopback canvas. Desktop restricted to owned normal 96-DPI root with scoped native messages, not physical mouse. No general production fallback or persistent pilot recipes.
- Local opt-in physical type/paste pilot: exact focused owned edit HWND, Default input desktop, equal medium integrity, bounded printable text, per-pair guarded input, release/clipboard cleanup and quarantine on uncertainty. Clipboard must be empty; never read existing clipboard contents. Five mock guard tests pass. Two real opted-in tests skipped because exact owned foreground was unavailable. No claim of positive real physical input acceptance.
- Bounded host goal program: allowlisted operations, dependencies, mandatory steps, stable plan identity, existing task runner and approval. Six-step real cross-app task, duplicate prevention, six malformed proposals rejected. Deterministic host grammar, not a real LLM.
- 37 independent development scenarios x 3 reset trials: 20 browser, 11 desktop, 6 security. Manifest still contains 60 scenarios x 3 formal trials, all not_run. No substitution of development results for formal acceptance.

## Fresh verification
Python: 111/111 independent trials (252.91s); focused 64 passed, 2 skipped (236.25s).
Rust enabled: 111/111 independent trials (224.32s); focused 64 passed, 2 skipped (179.97s).
350 passed executions total; four skips across backends, no failures or errors in these final sets. Physical pilot tests are the skips. Both acceptance runs have identical before/after source fingerprints, matching current source.
Ruff pass; Mypy 490 source files pass; complexity budget zero regressions; git diff --check pass (CRLF normalization warnings).
Existing Rust wheel selected by strict preflight; this does not prove that the UIA worker is Rust, nor add new acceleration kernels.
Evidence: docs/benchmarks/evidence/checkpoint-r14.json and two acceptance-r14 reports. Source hashes include 129 modified/untracked source files relative to base, not 129 files newly changed by R14.

## Measured desktop performance
Three cold paired runs, clean baseline vs candidate, exact independent file-effect digest. R13 candidate p50 open/observe 9354ms, task 15.92s. R14 candidate p50 open/observe 1343.12ms, task 9569.08ms. R14 clean baseline p50 open/observe 521.93ms, task 2568.86ms. The launch optimization materially reduced cold startup on this small sample, but total remains 3.73x baseline; action verification costs also remain. R14 sample peak tree RSS p50 245084160 vs baseline 146640896 bytes. No COM RPC counts, warm-soak, DPI matrix or real LLM latency measured. Raw paired benchmark reports retained.

## Open release gates
P00/N00: comprehensive benchmark and full performance targets.
P01: production transport/independent approval integration and actual ChatGPT connector.
P02/P03/P04: real positive foreground input, full safe raw keyboard/mouse/drag/hotkey/window switch; broader locator corpus, Explorer and modal acceptance.
P05: full fault, crash/restart and cleanup matrix (including real unknown effects).
P06: production visual route, holdout corpus, DPI/scale/occlusion matrix and validated physical route.
P07: actual tokenizer measurements, app-version/layout coverage and full performance targets.
P08: actual language model provider, authorized Telegram and ChatGPT test accounts, production cross-app gates.
P09/N09: 23 remaining independent scenario implementations (69 development trials); all 180 formal trials remain unaccepted; clean candidate Windows/Linux Python 3.11/3.12 CI, 1/24/72-hour continuous soak, independent audit, signed/reviewed release procedure.
No live service restart, production activation, commit, push or release. No claim of 100% completion.
