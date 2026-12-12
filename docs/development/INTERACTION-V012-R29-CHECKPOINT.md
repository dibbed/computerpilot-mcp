# R29 Reconciled Verification, Repairs & Traceability Checkpoint

**Date:** 2026-12-11
**Branch:** `feat/unified-interaction-v012` (`.worktrees/interaction-v012`)
**Base HEAD / Tree (pre-R29 commit):** `0546dc6f9253c3b0973ce1085d846a849266b53c` (`af123c4ec6690d6fd083830afbb961769cb1526c`)
**R29 Formal-Run Code/Test Fingerprint:** `source_count = 613`, `source_sha256 = 414b61f8020d8a10e503445724f520ada2dece8838a2ae6d1853fb759ae802f7`
**R29 Follow-Up Test/Docs Fingerprint (production runtime unchanged from `f569933`):** `source_count = 613`, `source_sha256 = 2d29ad8fe824ed3671345f95823ed51ad840203da89de9127cf7f31e75c77674`
**Manifest SHA-256 (`docs/development/interaction-v012-acceptance.json`):** `859239dbb8faccd869f7f4fa7aec6db66e60954eebd142684ba7195fc68a81cb` (`60` cases × `3` repetitions, unmodified)
**Complexity Budget SHA-256 (`docs/development/complexity-budget.json`):** `ee487ba96c1be2cdc67399d3dba3efd0808ea35a14809bc2911879e0d1c34417` (`34` entries, unmodified; `0` regressions)
**Native Wheel (`computerpilot_native-0.1.0-cp311-abi3-win_amd64.whl`):** Wheel SHA-256 `ba6fb59b9908fb97da3fce39b69b4bedead51a00c27cd7811281ace9179233c6`; `.pyd` SHA-256 `3bcf3b953772dbc225db21c37763c868940689e4c5cd760dbe178b839ff6c044`
**Traceability Matrix:** [`interaction-v012-traceability-r29.json`](interaction-v012-traceability-r29.json) (`91` R3 IDs: `69 VERIFIED_LOCAL`, `10 PARTIAL`, `12 BLOCKED`; `60` manifest cases: `26 passed_local_headless`, `34 blocked`; R28 artifacts preserved unchanged)

---

## 1. Completed Work & Code/Verification Fixes Across R29 (`R29.00`–`R29.07`)

### Separate Hotfix — PR #132 (`.worktrees/supervisor-recovery-hotfix`, branch `fix/supervisor-orphan-ownership`)
- Reconciled commit `53de49b` cleanly on top of remote `3ab1495` (identical trees `371cbac8`, fast-forward push with no force-push):
  - Extracted `_watch_runtime()` from `Supervisor.run()` in `scripts/supervisor.py` (complexity budget verified at `33 existing high-complexity functions, 0 regressions`).
  - Added strict Windows venv launcher vs `sys._base_executable` verification in `_matches_managed_runtime` and Windows parent-PID reuse regression coverage (`test_orphan_parent_exited_handles_pid_reuse_and_self_or_init_pid`) in `tests/test_supervisor.py`.
  - Verified locally (`git diff --check`, `ruff check .`, `mypy`, `scripts.complexity_budget`, `main.py --check`, `health_check`, `workflow_soak`, `225 passed, 1 skipped`) and confirmed **15/15 GitHub Actions checks passed** on exact pushed SHA `53de49bd1e` (`Release Gate`, `Test & Validate` Linux/Windows Python 3.11/3.12, `package`, `verify-bundle` ×4, `verify-wheel` ×4).
  - **Main checkout (`main`, `d645328`):** Kept strictly read-only and unmodified throughout (`scripts/supervisor.py` and `tests/test_supervisor.py` pre-existing edits untouched).

### Feature Work (`feat/unified-interaction-v012` in `.worktrees/interaction-v012`)
1. **`R29.01` CLI Lifecycle, Approval Binding & Control Fixes (`core/interaction/cli.py`, `core/interaction/task.py`, `tests/test_interaction_cli.py`):**
   - Fixed deterministic `task_request_id` review binding, secret `expected.equals` redaction, reverse partial-open cleanup, read-only `status` inspection (`WorkflowStore(..., recover=False)`), and stable task deadline across `--resume`.
2. **`R29.02` Safety Matrix, `ActionReceipt` & Recovery Verification (`core/interaction/actions.py`, `core/recovery.py`, `tests/test_interaction_p05_matrix.py`):**
   - Added Pydantic `@model_validator` `_sync_ledger_state` and validated `model_copy` so inconsistent `ledger_state` / `retry_allowed=True` / surface-mismatched `route` always fail validation.
   - Added `_is_interaction_conclusive_settled()`, `interaction_epoch_status()`, and `interaction_pre_dispatch_proven(owner, request_id)` in `core/recovery.py` and real child `Popen`+`kill()` post-dispatch & saturated-uncertain-eviction regression tests (`107 passed` across all 12 safety suites in both `python` and `rust` modes).
3. **`R29.03` Bounded Pre-Dispatch Repair Integration (`P08`):**
   - Wired `attempt_generation`, `PreDispatchRepairError`, `interaction_max_repairs`, `_prove_pre_dispatch`, `observation_progress_digest`, `PreDispatchWorkflowError`, `task_attempt_request_id`, and `max_repairs` cleanly across `workflow_actions.py`, `workflow_executor.py`, `plan.py`, `workflow.py`, `task.py`, `goal.py`, `goal_program.py`, `cli.py`, `tools/interaction/registry.py`, and `task_registry.py`.
   - Verified with expanded negative matrix + live Chromium rerender E2E tests across CLI task pause/resume, MCP `interaction_goal_start`, MCP `interaction_task_start`, `run_program`, and `run_admitted_plan` (`56 passed` in both modes).
4. **`R29.04` Formal Acceptance Runner Upgrade (`P09.1`):**
   - Rewrote `scripts/interaction_formal_acceptance.py` (`SCHEMA_VERSION = 2`) with real `ingest_partitions`, strict JUnit XML & `trial.json` SHA-256 verification, duplicate-JSON-key rejection, `DEDICATED_CASE_MAPPING`, all 7 `REQUIRED_RELEASE_GATES`, and added **`MCP_NATIVE_BACKEND=args.backend`** propagation so `--backend python` cleanly selects Python mode even inside `auto` hosts (`18 passed` acceptance unit/E2E checks in both modes).
5. **`R29.05` Vision Audit, Corpus Expansion & Native Kernel Benchmark (`N00`–`N09`, `P06`–`P07`):**
   - Added symmetric budget validation (`0 < timeout_sec <= 15`, `1 <= len(target) <= 256`) to `LocalIconTemplateMatcher._recognize` in `core/interaction/vision.py`.
   - Fixed `BrowserInteractionDriver._revalidate` & pre-dispatch handler in `tools/browser/interaction_adapter.py` so Playwright execution-context destruction on page navigation before dispatch settles as `not_dispatched` (`interaction_stale_target`) rather than false `uncertain`.
   - Added `tests/test_interaction_vision_r29_holdout.py` covering calibrated calibration/holdout icon splits (`8/8` calibration, `6/6` holdout, `0` false positives at `min_confidence=0.90`), deterministic `(y, x)` tie-break, metadata strip & masking, pixel bombs, budget rejections, and 9 live Chromium visual/masking/stale/overlay/provider-off semantic fallback scenarios.
   - Measured all 6 experimental candidate symbols (`interaction_match_indices_v1`, `interaction_reuse_indices_v1`, `interaction_batch_indices_v1` at `n=100/1000/5000`, `interaction_clip_rects_v1`, `interaction_transform_rects_v1`, `interaction_redaction_mask_v1`), `experimental_page_observation`, `experimental_make_delta`, shipped ABI v1 kernels (`changed_bytes`, `scan_json_depth_utf8`), 17 isolated cold subprocess probes, and a 242-node Chromium DOM multi-locator workload (`n00_n09_r29_paired_profile.json`). Published [`INTERACTION-V012-R29-HANDLE-AND-NATIVE-ADR.md`](INTERACTION-V012-R29-HANDLE-AND-NATIVE-ADR.md), clarifying R28's Chromium `+5` warmup handle artifact and recording `RETAIN PYTHON` for all 6 candidate symbols.
6. **`R29.06`–`R29.07` Post-Review Unit Coverage, Live OSV Audit & CI Snapshot (`P02.2`, `P02.5`, `P09.4`):**
   - Expanded `tests/test_interaction_launch_discovery.py` with PID-reuse (pre-verify & TOCTOU post-verify `process_created` drift), `session_id == 0` / cross-session mismatch, and `DesktopAttach` attach tests against `verify_window` (`2` tests total).
   - Expanded `tests/test_interaction_desktop_admission.py` with real SQLite `WorkflowStore` quarantine verification on `process_cleanup_incomplete` (`quarantined_resource_request_count == 1`) and subsequent `NotDispatched("resource_quarantined")` refusal (`5` tests total; `7 passed` in both `python` and `rust` modes).
   - Executed live `python -m scripts.audit_locked_dependencies --lock uv.lock` (`59` locked packages, `0` matched advisories at `2026-12-10T21:08:22+00:00`), archived at [`../security/evidence/2026-12-11/osv-python311-r29.json`](../security/evidence/2026-12-11/osv-python311-r29.json), and updated [`../security/DEPENDENCY-AUDIT-2026-12-07.md`](../security/DEPENDENCY-AUDIT-2026-12-07.md) and [`../security/INTERACTION-V012-REVIEW-PACKAGE.md`](../security/INTERACTION-V012-REVIEW-PACKAGE.md).
   - Recorded GitHub Actions verification & cross-platform fixes:
     - **PR #132 (`53de49bd1e`):** **15/15 checks passed**.
     - **PR #130 (`894e2e72fb`, `15/20` green, `5` failed):** Fixed (1) `tests/test_interaction_holdout_corpus_native.py:170` unconditional `NativeUIABackend()` instantiation failing on `Native acceptance (linux-amd64)`, `Native acceptance (linux-arm64)`, and `Test & Validate (Linux, 3.11/3.12)` via `NativeUIABackend() if os.name == "nt" else NativeUIABackend.__new__(NativeUIABackend)`; and (2) `tests/test_document_foundation.py` (`test_document_write_lock_serializes_same_target_and_allows_independent_targets`) `TimeoutError` under `Test & Validate (Windows, 3.11)` by isolating `config.SETTINGS` & `common.SETTINGS` (`state_dir=tmp_path`) and extending thread/barrier timeouts to `10s`/`15s`.
     - Added the `MAX_INTERACTION_REQUESTS = 4096` epoch-rotation operational runbook (`interaction_receipt_limit` / `interaction_epoch_status()` / `safe_to_retire`) to [`../troubleshooting.md`](../troubleshooting.md).

---

## 2. Final Verification Summary

| Check / Suite | Backend / Scope | Result (`Passed / Skipped / Failed`) | Notes |
|---|---|---|---|
| `git diff --check`, `ruff check .`, `mypy` (`555` files), `scripts.complexity_budget`, `compileall` (incl. `local_pc_mcp.py`) | Feature checkout | **PASS** (`0` regressions; `34` existing high-complexity functions) | Re-run after final docs/traceability writes |
| `main.py --check` across profiles | `observer` / `coding_core` / `full` / `full+preview` | **PASS** (`9` / `44` / `157` / `165` unique tools; `18,000` / `87,261` / `236,019` / `261,147` schema B) | Clean temp state dir |
| `scripts.health_check --json` & `scripts.workflow_soak --workflows 30 ... --json` | Split authority runtime | **PASS** (`tool_count=157`; `30` workflows, `0` leaked leases, `8/8` jobs) | Clean temp state dir |
| `cargo test --locked` (`native/Cargo.toml`) | Rust `1.89.0` | **9 passed, 0 failed, 0 ignored** | `cargo-fmt` / `cargo-clippy` components not installed locally |
| ABI3 wheel build (`maturin 1.16.0`) + isolated Python `3.11.9` & `3.12.8` smoke + packaging tests | Temp venvs + `tests/test_*mcpb*`, `release`, `stage_pypi`, `native_wheel*`, `managed_native_loading` | **PASS** (`153 passed, 1 skipped` symlink test) | Exact `.pyd` SHA-256 `3bcf3b95...` verified on `3.11.9` and `3.12.8` |
| Full non-GUI pytest suite (`CP_RUN_NATIVE_INTERACTION` unset, 4 clean filename partitions) | `CP_TEST_NATIVE_BACKEND=python` | **3,673 passed, 474 skipped, 0 failed** (`4,147` total) | Partitioned to avoid host commit-memory exhaustion (`22.42 / 23.47 GB` host commit during monolithic run) |
| Full non-GUI pytest suite (`CP_RUN_NATIVE_INTERACTION` unset, 4 clean filename partitions) | `CP_TEST_NATIVE_BACKEND=rust` | **3,835 passed, 312 skipped, 0 failed** (`4,147` total) | `+162` Rust candidate/geometry differential cases executed |
| Non-desktop Chromium-native E2E (`CP_RUN_NATIVE_INTERACTION=1`, 2 partitions) | `CP_TEST_NATIVE_BACKEND=python` | **76 passed, 0 failed** (`3` desktop EXE nodes deselected) | Ran all 28 non-desktop Chromium-native suites (`32` + `44`); earlier single-process run hit Playwright Chromium `Target crashed` at `#76/76`, passing cleanly partitioned & isolated |
| Non-desktop Chromium-native E2E (`CP_RUN_NATIVE_INTERACTION=1`, 2 partitions) | `CP_TEST_NATIVE_BACKEND=rust` | **76 passed, 0 failed** (`3` desktop EXE nodes deselected) | `32` + `44` passed (`0` failures) |
| Formal acceptance `--scope headless --allow-dirty --allow-partial --execute-native` | `--backend python` | **26/60 cases (`78/78` trials) passed, `34` blocked, `0` failed** | Archived in `docs/benchmarks/evidence/2026-12-10-r29-formal-headless/` |
| Formal acceptance `--scope headless --allow-dirty --allow-partial --execute-native` | `--backend rust` | **26/60 cases (`78/78` trials) passed, `34` blocked, `0` failed** | Archived in `docs/benchmarks/evidence/2026-12-10-r29-formal-headless/` |
| `tests/test_interaction_launch_discovery.py` + `tests/test_interaction_desktop_admission.py` (`P02.2`/`P02.5` followup) | `python` & `rust` | **7 passed, 0 failed** (both modes) | Covers `verify_window` PID-reuse/TOCTOU/session & real-store quarantine |
| `tests/test_interaction_holdout_corpus_native.py` + `tests/test_document_foundation.py` (CI fixes) | `python` & `rust` (with & without Chromium) | **8 passed, 1 skipped** / **9 passed, 0 failed** (with `CP_RUN_NATIVE_INTERACTION=1`) | Fixes Linux `NativeUIABackend()` failure & Windows 3.11 `document_write_lock` DB/timeout flake |
| `scripts.audit_locked_dependencies --lock uv.lock` (`P09.4`) | Online OSV `querybatch` | **59 packages, 0 advisories** | Archived in `docs/security/evidence/2026-12-11/osv-python311-r29.json` |
| `tests/test_interaction_local_model_native.py` (`P07`) | Live Qwen2.5-0.5B GGUF | **1 skipped** (`Explicit pinned local model fixture required`) | External weights/binary absent (`BLOCKED`) |

---

## 3. Genuine External Blockers Remaining (historical R29 policy)

**2026-12-12 scope clarification:** this section records the original checkpoint, not current vendor-specific release requirements. See [current Stable scope](INTERACTION-V012-STABLE-SCOPE.md) for the approved capability-based replacements. Historical results, hashes and blocker labels below are preserved; the revised manifest requires fresh qualification.

1. **Dedicated medium-integrity interactive Windows VM (`desktop`, `cross_app`, `security-focus-steal` — `10` dedicated + `24` synthetic non-headless GUI = `34` formal manifest cases).**
2. **External Telegram Desktop test account (`desktop-telegram-settings`, `desktop-telegram-draft`) and authorized ChatGPT connector (`cross_app-chatgpt`).**
3. **Pinned external `Qwen2.5-0.5B-Instruct-Q4_K_M` GGUF + `llama.cpp` server (`P07` live-model / live-tokenizer checks).**
4. **Dedicated uninterrupted `1h` / `24h` / `72h` soak runs (`P09.5`) and independent human security reviewer (`P09.2`).**
5. **Version bump (`pyproject.toml`, `core/config.py`), release PR merge to `main`, tagging, PyPI/MCPB publishing, and live service upgrade (explicitly requires owner release authorization after blocked gates clear).**
