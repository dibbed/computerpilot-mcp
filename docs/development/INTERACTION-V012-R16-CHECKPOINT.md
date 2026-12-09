# Interaction v0.12 development checkpoint R15–R16

Date: 2026-12-10. Branch: `feat/unified-interaction-v012`. This is a local development checkpoint, not a phase exit or a release candidate.

## Immutable source history

- Previous main/base: `d645328933d242de3f3b6a22bd07224273eb32ba`.
- User-authorized preservation checkpoint: `2ef1da0f944e144d4e799c9b4494c982f51527ce`, 180 changed files (44,215 insertions, 118 deletions). All inventoried tracked/untracked project changes were staged explicitly; no binary, >1 MB or obvious credential-pattern match was found in the candidate files. The pattern scan is not a comprehensive secret audit.
- R15 profiling implementation: `67da998d9eb14af0626dfe3506f3050b1d3afc6f`.
- R15 evidence: `24918a4f8b2e81c8fceba916968f48e4ad2c3e21`.
- R16 delta optimization: `322378e7fca64f203c3315079604248eff5b00a9`.
- Whitespace-only correction in two pre-existing tests: `4713ee65f20ae713f33ed9328edb34059b74a43e`.

The pre-existing R14 evidence was retained unchanged. The handoff audit found eleven source hash mismatches before this checkpoint; do not treat R14 acceptance as current-source verification. The local development commits do not change the reported product version or enable new MCP routes. No push, merge, tag, release, or intentional restart was performed.

## R15: P00/N00 measurement advancement

`scripts/interaction_profile.py` now calls the production exact matcher and measures production bounded query, delta creation, delta reconstruction, serialization and JSON validation over deterministic synthetic trees (100, 1,000, 5,000 nodes, ten percent changed). The reference projection, exact reconstruction, round-trip and deterministic results are checked. Raw CPU and wall samples, first measured call and warmed measurements are recorded separately. First measured call is not a fresh-process cold start. Locator comparisons alternate order with three warmups; observation operations use independent warmed samples.

`tests/test_interaction_profile.py` was added. The new test initially failed with the expected missing profiling API, then passed with the implementation. The focused run returned 206 passed.

Baseline: `docs/benchmarks/evidence/interaction-profile-r15.json` (SHA-256 `ebe33af44951270ab36ab71dfe1b1eafaf42641ebd3f2088e8e719ac2b3323af`), measured at clean source `67da998d9eb14af0626dfe3506f3050b1d3afc6f`. Managed job `a28bfa30df024f55ab8d5d681f29ff28` succeeded, exit 0.

## R16: P07/N07-related Python hot-path improvement

The R15 synthetic measurements identified delta construction/reconstruction as the slowest measured observation operations. Code inspection found that the same observation was serialized separately for the size check and digest. `core/interaction/delta.py` now computes the size and SHA-256 from the same bounded serialization. Reference matching, delta representation, digest semantics, ownership/snapshot/revision checks, byte cap and fail-closed reconstruction are retained. The change is an isolated pure-data optimization, not activation of a later product phase.

A regression test in `tests/test_interaction_delta.py` initially failed because four snapshot serializations occurred instead of two. It passes after the change; the existing duplicate, stale and invalid digest tests pass as well. Focused R16 run: 214 passed.

After: `docs/benchmarks/evidence/interaction-profile-r16.json` (SHA-256 `c2dd4c1ee3b5323ffe0b689eb35373793a69ec078e622b2d0b0ba26500c3aa25`), measured at clean source `322378e7fca64f203c3315079604248eff5b00a9`. Managed job `266917cbdcda498db98c70dda2bd3e12` succeeded, exit 0. All listed source hashes matched the measured snapshot when checked.

30 warmed samples per size and operation, same synthetic workload and host:

| Nodes | Operation | R15 p50 ms | R16 p50 ms | R15 p95 ms | R16 p95 ms |
|---:|---|---:|---:|---:|---:|
| 100 | make_delta | 0.772 | 0.565 | 0.860 | 0.594 |
| 100 | apply_delta | 0.594 | 0.395 | 0.650 | 0.442 |
| 1,000 | make_delta | 9.743 | 5.695 | 13.628 | 6.430 |
| 1,000 | apply_delta | 6.709 | 4.293 | 13.046 | 4.984 |
| 5,000 | make_delta | 45.967 | 33.217 | 59.619 | 43.374 |
| 5,000 | apply_delta | 38.678 | 26.380 | 80.093 | 55.122 |

The 5,000-node delta output remained 237,084 bytes and the full observation remained 1,250,437 bytes, with exact reconstruction verified. The observed p95 reductions were approximately 27.2% and 31.2%. These are separate sequential benchmark runs, not alternating before/after source pairs; uncontrolled run-to-run variance is visible in unchanged operations. They are exploratory timings, not proof of causal end-to-end benefit, production p95, or a native shipping gate. The deterministic four-to-two serialization reduction is independently regression-tested. No new Rust kernel was added.

## Current verification and limitations

Actual interpreter: Windows Python 3.12.8 system environment. Installed MCP 2.0.0, Pillow 12.1.1, Playwright 1.60.0, UIAutomation 2.0.29, Ruff 0.12.12, Mypy 1.10.1, pytest 8.4.2; Maturin not installed. These differ from the earlier R14 reported environment; Mypy is below the project's declared minimum 1.17. A native wheel is unavailable in this environment, as both profile runs reported strict Rust mode unavailable. The Cargo and native package metadata still pin PyO3 0.30.1, abi3-py311 and Maturin 1.16.0. Do not count Python tests as Rust parity.

- Initial focused Python tests and targeted Ruff passed before the preservation commit. Initial staged diff check exposed two extra blank EOF lines; a separate later commit fixed them.
- Full Ruff (0.12.12) returned 55 diagnostics: 41 UP038 and 14 RUF012. This includes legacy paths and several changed paths; a version-matched clean baseline comparison has not yet been performed. Do not claim full lint success or blindly change unrelated code.
- Targeted Ruff passed for the new profiling and delta code/tests.
- Final `git diff --check d645328..HEAD` passed. Complexity Budget: 34 existing high-complexity functions, zero regressions.
- Final focused Python run at `4713ee65f20ae713f33ed9328edb34059b74a43e` with `CP_TEST_NATIVE_BACKEND=python`, `PYTHONDONTWRITEBYTECODE=1`, confirmed Python selected: 241 passed, 2 deselected, 1 warning (cache_dir configuration warning due to disabled cache provider). Suites: profile, delta, query, matching, engine, fault authority, goal, goal program, model provider; selector `-k "not real"`. Counts overlap earlier runs and must not be summed.
- One attempted combined Ruff/Complexity/Mypy command returned `operation_already_uncertain`. Operation journal `ea6ba53f55934ea4b733009d0201c56a` records runtime ended without known result. Its result is unknown; no reconciliation claim, acknowledgment, or blind mutation replay was made. Independent read-only Ruff and Complexity checks subsequently returned terminal results. Mypy verification remains open.
- Formal manifest SHA-256 `859239dbb8faccd869f7f4fa7aec6db66e60954eebd142684ba7195fc68a81cb`: all 60 cases still `not_run`, 180 formal trials outstanding. No real GUI, ChatGPT, Telegram or provider inference test was performed during this continuation.
- No current full Windows/Linux test matrix, real task benchmark, actual native wheel parity, FFI/COM profiling, duration soak, independent audit or release artifact verification was completed.

## Remaining work / next dependency

P00/N00 remain PARTIAL. The immutable snapshot and synthetic profile are useful advancements, not exit criteria satisfaction. Establish an isolated version-matched development environment with the pinned optional native wheel; run full Ruff, Mypy, relevant broader tests and compare legacy/candidate profiles using a clean v0.11 baseline. Profile real owned Browser/Windows tasks, COM/Playwright round trips, FFI/copy cost, process-tree RSS/CPU, memory slope and event-loop lag. Reproduce historical Windows regressions and establish per-hotspot decisions using the preregistered gates before selecting any new Rust kernel.

The unified handoff R3 remains the full requirement list: P01 authorized Desktop and durable trusted transport, P02–P06 real guarded native operations and visual grounding, P07 context/recipe/memory, P08 durable goal/provider and cross-app, P09/N09 formal acceptance/CI/soak/release. No phase is declared DONE; no gate or scope is removed. Preserve the existing fixtures and prior work. Continue from the committed branch, not from scratch.
