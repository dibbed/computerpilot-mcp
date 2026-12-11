# R28 Reconciled Baseline, Implementation Summary & Traceability Checkpoint

**Branch:** `feat/unified-interaction-v012` (`.worktrees/interaction-v012`)
**Base HEAD:** `0546dc6f9253c3b0973ce1085d846a849266b53c` (Feature Tree `af123c4ec6690d6fd083830afbb961769cb1526c`)
**Manifest SHA-256 (`docs/development/interaction-v012-acceptance.json`):** `859239dbb8faccd869f7f4fa7aec6db66e60954eebd142684ba7195fc68a81cb` (`60` cases x `3` repetitions, unmodified)
**Complexity Budget SHA-256 (`docs/development/complexity-budget.json`):** `ee487ba96c1be2cdc67399d3dba3efd0808ea35a14809bc2911879e0d1c34417` (`34` entries; `0` regressions)
**Native Wheel (`computerpilot_native-0.1.0-cp311-abi3-win_amd64.whl`):** Wheel SHA-256 `ba6fb59b9908fb97da3fce39b69b4bedead51a00c27cd7811281ace9179233c6`; `.pyd` SHA-256 `3bcf3b953772dbc225db21c37763c868940689e4c5cd760dbe178b839ff6c044`
**Traceability Matrix ([`interaction-v012-traceability.json`](interaction-v012-traceability.json)):** `91` R3 IDs (`69` `VERIFIED_LOCAL`, `10` `PARTIAL`, `12` `BLOCKED`) + `60` formal manifest cases (`26` `passed_local_headless`, `34` `blocked`).

---

## 1. Completed Scope Across Worktrees

### Separate Hotfix — PR #132 (`.worktrees/supervisor-recovery-hotfix`, branch `fix/supervisor-orphan-ownership`)
- Extracted `_watch_runtime()` from `Supervisor.run()` in `scripts/supervisor.py` and added Windows venv launcher vs `sys._base_executable` identity test in `tests/test_supervisor.py` (`+137/-61` vs `66dccfb`).
- Verified cleanly against complexity budget (`33` existing high-complexity functions, `0` regressions), Ruff, Mypy (`386` files), `main.py --check`, `scripts.health_check --json`, and `472 + 69` supervisor/transport/recovery pytest cases (awaiting owner commit/push/merge authorization).

### Feature Work (`feat/unified-interaction-v012` in `.worktrees/interaction-v012`)
1. **Step 3 (`P00/N00`, `P01/N01`):**
   - Clean `0546dc6` 30-rep paired benchmarks & Stage Attribution saved in `docs/benchmarks/evidence/2026-12-10-p00-n00-r28/` and analyzed in [`INTERACTION-V012-P00-N00-ADR.md`](INTERACTION-V012-P00-N00-ADR.md).
   - Added durable CLI lifecycle subcommands (`run --task-id [--pause-after] [--resume] [--owner] [--no-rebind]`, `status`, `cancel`) in `core/interaction/cli.py` reusing `core/interaction/task.py`, plus parameterized FFI panic/oversize/ABI/bridge checks in `tests/test_interaction_native_bridge.py` and `tests/test_interaction_cli.py`.
2. **Step 4 (`P02–P04`):**
   - Added `tests/test_interaction_holdout_corpus_native.py` (`240` normalized UIA family nodes, `>120` live headless Chromium DOM holdout controls with open shadow/nested iframe/Persian ZWNJ/diacritics/`ß`, unsupported verb fail-closed checks, and `1` COM `BuildUpdatedCache` vs `8`/`4` uncached comparison) and DPI/negative-origin geometry tests in `tests/test_interaction_native_geometry.py`.
   - Published backend capability matrix and `RETAIN PYTHON` decisions for `interaction_match_indices_v1` (`N03`), `interaction_clip_rects_v1`/`interaction_transform_rects_v1` (`N04`) in [`INTERACTION-V012-P02-P04-MATRIX-ADR.md`](INTERACTION-V012-P02-P04-MATRIX-ADR.md).
3. **Step 5 (`P05`):**
   - Implemented explicit `LedgerState` (`validated`, `not_dispatched`, `may_have_dispatched`, `verified`, `failed_known`, `uncertain`, `cancelled_before_dispatch`, `cancelled_after_dispatch`), `map_ledger_state()`, `action_route()`, and safe settled-record capacity eviction (`ActionGate._evict_settled_for_capacity`, backed by `OperationRecoveryJournal.settled_interaction_keys()`) in `core/interaction/actions.py`, `core/recovery.py`, and `core/interaction/engine.py`.
   - Verified with `tests/test_interaction_p05_matrix.py` (1,100+ durable actions with `uncertain`/`dispatch_pending` pinned against eviction) and R18/R23/R25 reproducer checks, documented in [`INTERACTION-V012-P05-SAFETY-ADR.md`](INTERACTION-V012-P05-SAFETY-ADR.md).
4. **Step 6 (`P06–P08`, `N06–N07`):**
   - Added `LocalIconTemplateMatcher` (`core/interaction/vision.py`) with multi-scale inverted-polarity Pillow template matching, preregistered `4/4` calibration + `3/3` independent holdout + `0%` decoy/occluded false singletons, and live Chromium `<canvas>` non-text `visual_click` HTTP POST proof (`tests/test_interaction_vision_holdout.py`).
   - Verified `85.15%` UTF-8 JSON task-context bytes reduction (`695,653 B -> 103,284 B`) across 20 Chromium steps + memory/recipe drift/secret fail-closed checks (`tests/test_interaction_context_task_native.py`), and published `N06` (`1.034x–1.142x` pure mask -> `RETAIN PYTHON`) & `N07` (`0.302x` delta -> `RETAIN PYTHON`) in [`INTERACTION-V012-P06-P07-ADR.md`](INTERACTION-V012-P06-P07-ADR.md).
   - Implemented `run_plan_with_repair(..., max_repairs <= 2)` in `core/interaction/plan.py` (pre-dispatch `not_dispatched`/pre-approve staleness only; zero-progress & post-dispatch stop immediately) and verified live Chromium DOM rerender recovery + all 7 `AppFamily` profiles (`generic`, `chromium`, `edge`, `notepad`, `explorer`, `vscode`, `telegram`) in `tests/test_interaction_p08_workflows.py`.
5. **Step 7 (`P09`, Handle Diagnostic, Security Package & Release Prep):**
   - Added `scripts/interaction_formal_acceptance.py` and `tests/test_interaction_formal_acceptance.py`; ran `78` independent fresh-subprocess headless Browser+Security trials in Python mode (`26` passed cases, `78/78` trials, `34` blocked cases, `0` failed) and `78` in Rust mode (`26` passed cases, `78/78` trials, `34` blocked cases, `0` failed) saved in `docs/benchmarks/evidence/2026-12-10-formal-headless-r28/`.
   - Proved `0` leaked Win32 OS handles across 500 `computerpilot_native` FFI calls and `0.0` `root_handles_slope_per_hr` across 80 warm Chromium cycles in both modes ([`INTERACTION-V012-HANDLE-SOAK-DIAGNOSTIC.md`](INTERACTION-V012-HANDLE-SOAK-DIAGNOSTIC.md)).
   - Prepared [`INTERACTION-V012-REVIEW-PACKAGE.md`](../security/INTERACTION-V012-REVIEW-PACKAGE.md), [`V0.12.0-RELEASE-NOTES.md`](../V0.12.0-RELEASE-NOTES.md), and `CHANGELOG.md` `[Unreleased]` entry (`2026-12-10`), leaving `pyproject.toml` and `core/config.py` at `0.11.0` pending owner release authorization.

---

## 2. Genuine External Blockers Remaining

1. **Dedicated medium-integrity interactive Windows VM / hosted Explorer VM** (`P02.2`, `P02.4`, `P02.5`, `N04.3`, `P04.4`, `P04.5`, plus `desktop-switch`, `desktop-keyboard`, `desktop-hotkey`, `desktop-mouse`, `desktop-drag`, `desktop-explorer`, `security-focus-steal`).
2. **Non-personal isolated GUI desktop session** for the `22` WinForms/WPF/Notepad synthetic GUI manifest cases deferred to preserve personal workstation integrity.
3. **Disposable authorized Telegram Desktop test account/window** (`P08.7`: `desktop-telegram-settings`, `desktop-telegram-draft`).
4. **Authorized ChatGPT connector & candidate HTTPS tunnel activation** (`P08.8`: `cross_app-chatgpt`).
5. **Pinned external `Qwen2.5-0.5B-Instruct-Q4_K_M` GGUF + `llama.cpp` b6500 runtime** (`P07.1`/`N07.3`/`P08.3` live-model checks).
6. **Dedicated uninterrupted 1h / 24h / 72h continuous soak host** (`P09.5`) and **independent human security reviewer** (`P09.2`).
7. **Cross-platform Linux CI push, release version bump/PR/tag/publish, and live service cutover authorization** (`Native.8`/`N09.3`/`P09.3`/`P09.7`/`P09.8`).
