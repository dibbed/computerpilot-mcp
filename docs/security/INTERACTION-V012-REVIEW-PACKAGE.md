# ComputerPilot MCP v0.12.0 — Independent Security & Dependency Review Package

**Date:** 2026-12-10
**Worktree:** `.worktrees/interaction-v012` (`feat/unified-interaction-v012`, base commit `0546dc6f9253c3b0973ce1085d846a849266b53c`)
**Review Status (`P09.2`):** **`BLOCKED`** on external independent human reviewer / security auditor. Self-review and dependency scans below do not substitute for independent third-party review.

---

## 1. Threat Model & Trust Boundaries Summary

| Boundary | Enforcement Mechanism | Source / Verification |
| --- | --- | --- |
| Surface Ownership & Generation Fencing | Every `SurfaceRef` binds `surface_id`, `owner`, `epoch`, `kind`. Cross-owner inspect/act/close/verify fails closed with `interaction_wrong_owner`; closed/expired/epoch-drifted surfaces fail with `interaction_stale_surface`. | `core/interaction/engine.py`, `tests/test_interaction_durable_identity.py`, `tests/test_interaction_p05_matrix.py` |
| Pre-Dispatch vs Post-Dispatch Safety (`P05`) | Strict 8-state ledger mapping (`validated`, `not_dispatched`, `may_have_dispatched`, `verified`, `failed_known`, `uncertain`, `cancelled_before_dispatch`, `cancelled_after_dispatch`) validated on construction and `model_copy`, `retry_allowed = False`, durable journal dispatch barriers (`OPERATION_RECOVERY.interaction_pre_dispatch_proven`), uncertain outcomes fence the live surface and forbid replay. Bounded repair (`max_repairs <= 2`) across `run_plan`, `run_admitted_plan`, `run_plan_task`/CLI, `run_goal`/MCP, `run_program`, and `WorkflowExecutor` triggers only on pre-dispatch `not_dispatched` target drift with canonical progress proof, a new `request_id`, and fresh caller approval. `BrowserInteractionDriver._revalidate` classifies Playwright execution-context destruction on page navigation as `not_dispatched` rather than false `uncertain`. | `core/interaction/actions.py`, `core/interaction/plan.py`, `core/interaction/task.py`, `tools/browser/interaction_adapter.py`, `tests/test_interaction_p05_matrix.py`, `tests/test_interaction_p08_workflows.py` |
| Ephemeral Cache Retention & Eviction (`P05`) | `ActionGate` enforces `1024` live ephemeral capacity and evicts up to `128` oldest settled (`verified`/`not_dispatched`) records only when verified in `OPERATION_RECOVERY.settled_interaction_keys()`; never evicts `uncertain` or `dispatch_pending`. | `core/interaction/actions.py`, `core/recovery.py`, `tests/test_interaction_p05_matrix.py` |
| Native Physical & Window Pilots | Default disabled (`allow_physical_pilot=False`, `allow_visual_pilot=False`); requires reviewed scope, desktop surface kind, exact structural target predicates, and foreground focus validation (`SendInput` / Explorer tests blocked on personal desktop, isolated in dedicated VM runner). | `tools/desktop/`, `scripts/interaction_dedicated_acceptance.py` |
| Visual Grounding & Redaction | Only redacted crops enter `LocalOCRGrounder` / `LocalIconTemplateMatcher`; both enforce bounded PNG decode (`MAX_PNG_BYTES = 8 MiB`, `MAX_PIXELS = 4 MP`) and budget validation (`0 < timeout_sec <= 15`, `1 <= len(target) <= 256`); candidates never directly authorize input without `stage_visual` -> `approve` -> `act(visual_click)`. | `core/interaction/vision.py`, `core/interaction/native_image_candidate.py`, `tests/test_interaction_vision_holdout.py`, `tests/test_interaction_vision_r29_holdout.py` |
| Local Memory & Recipe Confidentiality | `UIMemory` persists only keyed HMAC digests (`journal_key`), rejecting symlinks/reparse points and untrusted mutations (`ToolError: interaction_memory_storage`). `RecipeCatalog` forbids persisted slot secrets and revalidates executable identity + host version before replay. | `core/interaction/memory.py`, `core/interaction/recipe_catalog.py`, `tests/test_interaction_context_task_native.py` |
| Opt-In Local Model & Profile Allowlists | `LocalModelProgramPlanner` enforces explicit operator consent (`consent=True`), loopback-only non-streaming JSON schema responses (`_MAX_REQUEST`/`_MAX_RESPONSE = 65_536 B`), and host-owned `GoalProgram` compilation. `ReviewedAppProfile` restricts `explorer` to read-only and `telegram` to `open_settings`/`fill_draft`/`clear_draft`. | `core/interaction/model_provider.py`, `core/interaction/app_profiles.py`, `tests/test_interaction_p08_workflows.py` |
| Native Rust Extension (`computerpilot_native`) | PyO3 `0.30.1` (`abi3-py311`), zero `unsafe` blocks in interaction kernels, >16 MiB packet guard, `PanicException` catching at boundary. | `native/crates/`, `core/native_acceleration.py`, `tests/test_interaction_native_bridge.py` |

---

## 2. Dependency, Crate & License Inventory (`P00.3`, `P09.4`)

- **Python Runtime Floor (`>= 3.11`):** Approved in v0.11.0 to retire vulnerable Pillow 12.x (`Pillow 13.0.0`, `mcp==2.2.0`, `opentelemetry-api`, `pypdf>=6.21.4`). See [`DEPENDENCY-AUDIT-2026-12-07.md`](DEPENDENCY-AUDIT-2026-12-07.md).
- **Live OSV Lockfile Audit (`2026-12-10T21:08:22+00:00`):** `python -m scripts.audit_locked_dependencies --lock uv.lock --output docs/security/evidence/2026-12-11/osv-python311-r29.json` returned `{"packages": 59, "matched_versions": []}` across `uv.lock` (`sha256:61836e39974bed631395d3c51d5b3bf165e51066670ddfa952260a83efa41aea`). See [R29 OSV report](evidence/2026-12-11/osv-python311-r29.json).
- **Verified `.venv` Package Licenses (`0546dc6` measurement):**
  - Permissive licenses only (`MIT`, `Apache-2.0`, `BSD-3-Clause`, `PSF`, `MIT-CMU`, `Apache-2.0 OR BSD-3-Clause`) across `mcp==2.2.0`, `pydantic==2.14.4`, `playwright==1.65.3`, `uiautomation==2.0.29`, `psutil==7.2.2`, `pillow==13.0.0`, `uvicorn==0.56.0`, `anyio==4.16.0`, `pywin32==312`, `cryptography==51.0.1`.
- **Rust Crate Lock & Reviewed Advisories ([`native/license-inventory.json`](../../native/license-inventory.json)):**
  - `Cargo.lock` SHA-256: `93b380a1aaa358e151c18bf93ecc5972c1b99d98daf0d58a90070ac4f05fee53`
  - Crates: `pyo3==0.30.1` (`+ pyo3-build-config`, `pyo3-ffi`, `pyo3-macros`, `pyo3-macros-backend`), `heck==0.5.0`, `libc==0.2.191`, `once_cell==1.21.4`, `portable-atomic==1.15.0`, `proc-macro2==1.0.107`, `quote==1.0.47`, `syn==3.0.10`, `target-lexicon==0.13.6`, `unicode-ident==1.0.27`.
  - RustSec baseline revision: `ab9242e9d6f90f5921c88571c444e89fe3c190fe` (`8` reviewed/exempted advisories recorded).
- **External Model Weights (`Qwen2.5-0.5B-Instruct-Q4_K_M` / `llama.cpp`):**
  - Not bundled, not present on host, never auto-downloaded (`P08.3` external live-model execution remains `BLOCKED`).

---

## 3. Independent Reviewer Checklist (`P09.2` — Open Gate)

For future acceptance, apply the [general computer-use scope](../development/INTERACTION-V012-STABLE-SCOPE.md). This clarification does not reduce independent review requirements or authorize any additional action.

An independent reviewer outside the implementation session must inspect and sign off on:
1. Cross-platform CI runs on exact PR head commits (online `Test & Validate`, `Native kernels`, `Native acceptance`, `Release Gate`, `verify-wheel`, `verify-bundle`, and `package`).
2. `git diff` across `core/interaction/`, `tools/browser/`, `tools/desktop/`, `core/recovery.py`, and `native/crates/` for replay, privilege escalation, focus/window spoofing, path traversal/symlinks, and redaction leaks.
3. Dedicated VM physical foreground (`desktop-switch`, `desktop-keyboard`, `desktop-hotkey`, `desktop-mouse`, `desktop-drag`, `security-focus-steal`), Explorer (`desktop-explorer`), real general desktop application navigation/local editing, actual compatible MCP client/transport task reconnect with independent effect evidence, and pinned local Qwen2.5-0.5B GGUF verification. Named-app and hosted-connector compatibility claims are separate optional tests; verify the coordinated formal-manifest migration without lowering any security oracle.
4. Linux `amd64`/`arm64` native wheel builds, license checks, and CI release packaging gates.
