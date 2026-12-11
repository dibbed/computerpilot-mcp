# R28 P05 Safety, Durable Receipts, Retention & Failure Investigation Report

**Branch:** `feat/unified-interaction-v012`
**Base Commit:** `0546dc6f9253c3b0973ce1085d846a849266b53c` + R28 `P05` hardening (`core/interaction/actions.py`, `core/interaction/engine.py`, `core/recovery.py`)
**Safety Policy:** Python retains exclusive authority over policy, admission, dispatch barriers, receipts, reconciliation, and retries. Uncertain outcomes never auto-replay or downgrade.

---

## 1. Complete Public 8-State Ledger Mapping (`P05.2`)

`core/interaction/actions.py` preserves the established `ActionReceipt.outcome` contract (`Literal["verified", "not_dispatched", "uncertain"]`) while exposing canonical 8-state ledger classification (`ActionReceipt.ledger_state`), deterministic execution route (`ActionReceipt.route` via `action_route(verb, surface_kind)`), `evidence`, `elapsed_ms`, and `retry_allowed = False`:

| Required Ledger State | Runtime Origin | `ActionReceipt.outcome` | `evidence` / Durable State |
|---|---|---|---|
| `validated` | `ActionGate.approval_state()` (valid unexpired digest-matched grant before `begin()`) | *(pre-dispatch grant)* | Exact owner + request HMAC bound, 30s TTL |
| `may_have_dispatched` | `ActionGate.begin()` / active journal `may_dispatch` checkpoint | `uncertain` | `"dispatch_pending"` |
| `verified` | Driver verified postcondition + durable finish (`succeeded` at `may_dispatch`) | `verified` | `"expected_transition_observed"` (`elapsed_ms >= 0`) |
| `not_dispatched` | Pre-barrier refusal (`NotDispatched`, stale target, unsupported verb, wrong owner/origin) | `not_dispatched` | Refusal code (`durable_pre_dispatch_failure`, `interaction_unsupported`, etc.) |
| `failed_known` | Explicit known pre-dispatch preparation failure (`NotDispatched("interaction_prepare_failed", ...)`) | `not_dispatched` | `"interaction_prepare_failed"`, `"interaction_dispatch_refused_known"`, `"durable_pre_dispatch_known_failure"` |
| `cancelled_before_dispatch` | `CancelledBeforeDispatch` before crossing native dispatch barrier | `not_dispatched` | `"interaction_cancelled_before_dispatch"` |
| `cancelled_after_dispatch` | Cancellation after dispatch barrier / post-effect loss | `uncertain` | `"cancelled_during_dispatch"`, `"interaction_cancelled_after_dispatch"` |
| `uncertain` | Timeout, crash, post-effect ack loss, or unknown state after barrier | `uncertain` | `"effect_not_verified"`, `"durable_effect_uncertain"`, `"interaction_request_exists"` |

Live dispatches and `InteractionEngine._durable_receipt()` produce identical `route`, `ledger_state`, `retry_allowed`, and `digest` fields so retries across process restarts preserve strict `==` receipt equality.

---

## 2. Long-Lived Capacity & Durable Retention (`P05.7`)

- **Problem Found (`ActionGate` 1,024 Saturation):** Previously `ActionGate` hard-capped `len(_approvals) + len(_receipts) >= 1024` unconditionally (`interaction_receipt_limit`), terminating any long-lived engine after 1,024 actions even when every receipt was already durably persisted in `OPERATION_RECOVERY`.
- **Implemented Fix (Safety-Preserving Durable-Backed Batch Eviction):**
  1. Ephemeral `ActionGate` without durable backing (`_recovery is None`) retains its strict `1024` hard ceiling (`test_ephemeral_action_gate_without_durable_backing_still_caps_at_1024`).
  2. When `OPERATION_RECOVERY` is enabled (`InteractionEngine._settled_durable_batch`), upon reaching `1024` live entries, `ActionGate._evict_settled_for_capacity` verifies up to `128` oldest `verified` / `not_dispatched` entries in **one locked journal scan** (`OperationRecoveryJournal.settled_interaction_keys`) and evicts ONLY confirmed `succeeded` / `failed` entries from in-memory caches (`_receipts` and `_receipt_digests`).
  3. **Strict Unresolved Invariant:** Entries with `outcome == "uncertain"` or `evidence == "dispatch_pending"` are **never** evicted from memory.
  4. **Replay Protection Retained:** Evicted requests still reside in `operation-recovery.jsonl` (`MAX_INTERACTION_REQUESTS = 4096` per journal epoch, preserving `test_capacity_never_evicts_duplicate_protection`). Retrying an evicted `request_id` hits `InteractionEngine._durable_receipt()` and returns the exact read-only receipt; altering any request field with an evicted ID still fails closed with `interaction_request_conflict`.
  5. Verified by `tests/test_interaction_p05_matrix.py::test_durable_backed_engine_surpasses_1024_while_retaining_uncertain_and_replay_fence` across `1,100` sequential durable actions + pinned uncertain action (`~75s` due to Windows NTFS `os.fsync` per begin/checkpoint/finish record — note this NTFS fsync cost also explains bounded continuous soak cycle throughput).

---

## 3. Verification Summary (`P05`)

- `ruff check`, `mypy` (`4` touched files), `scripts.complexity_budget` (`0 regressions`): pass.
- `tests/test_interaction_p05_matrix.py` + 12 core `P05` safety/durable/cancellation/replay/fault/policy/deadline suites (including real Chromium cancellation boundary tests `CP_RUN_NATIVE_INTERACTION=1`):
  - `CP_TEST_NATIVE_BACKEND=python`: **`57 passed` in 75.47s** (`0 failed, 0 skipped`).
  - `CP_TEST_NATIVE_BACKEND=rust`: **`57 passed` in 76.74s** (`0 failed, 0 skipped`).
- Covers: all 8 states, >1,024 retention with unresolved pinning, altered payload conflict, wrong owner, expired/revoked approval, `CancelledBeforeDispatch`, post-effect Chromium cancel + compaction + restart, wrong PID/generation/protocol downgrade, corrupt/missing DPAPI journal key, COM worker deadline/admission isolation.

---

## 4. Historical Failure Investigation (`P05.10`)

Local forced-`rust` reproduction (`ba6fb59b...` wheel, `CP_RUN_NATIVE_INTERACTION=1`) against documented historical failures:
- **R18 (`test_exec_cost_real_sdk_paths_are_equivalent_and_isolated`), R23 (`test_document_write_lock_serializes_same_target_and_allows_independent_targets`), R25 (`test_fifty_concurrent_edits_keep_all_changes`, `test_failed_safe_refactor_invalidates_after_rollback`, `test_lost_git_stage_result_reconciles_without_replay`, plus full `test_filesystem_registry.py` & `test_workflow_durable_reconciliation.py`):** **22 passed** initially + **2 consecutive 3/3 passes** of the R25 subset (`0 failures` locally in Rust mode). Note R25 already landed per-path ref-counted `WorkflowStore` borrowing/locking (`tests/test_native_admission_store_sharing.py`).
- **Unresolved Historical Risks (Honest Scope):**
  - Passing locally does NOT prove the deterministic root cause of intermittent Windows CI timing flakes under R18/R23/R25 (`document_write_lock`, `fifty_concurrent_edits`) when runner scheduling spikes occur.
  - **R5 COM `RPC_E_DISCONNECTED` / access violation (`-1073741819`), R7 double-toggle (`toggle:True` + `toggle:False` from single dispatch), R13 HWND failures, R24 `desktop-set-2` lost result after `may_dispatch`:** No pure-Rust interaction candidate was active in R24 (`desktop-set-2` ran Python+legacy COM worker); R24 added private absolute monotonic cutoff (`0.5s` flush margin) and R27 added correlated PID/create-time/single-use `may_dispatch` fencing. Because synchronous Win32 COM calls inside external workers cannot be forcefully aborted without worker termination & claim quarantine, `may_dispatch` crashes/timeouts remain classified `uncertain` (`record.uncertain = True`) and fenced against blind replay rather than silently fixed.
