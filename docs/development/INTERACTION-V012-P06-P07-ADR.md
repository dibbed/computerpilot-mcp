# Interaction v0.12.0 — P06 Visual Grounding & P07 Context/Memory/Recipe ADR

**Date:** 2026-12-10
**Worktree:** `.worktrees/interaction-v012` (`feat/unified-interaction-v012`, base `0546dc6f9253c3b0973ce1085d846a849266b53c`)
**Raw Benchmark Evidence:** [`n06_n07_bench.json`](../benchmarks/evidence/2026-12-10-p06-p07-r28/n06_n07_bench.json)

---

## 1. P06 — Bounded Local Visual Grounding & Non-Text Icon Matching

### Implemented Production Scope
- `core/interaction/vision.py` retains `LocalOCRGrounder` (read-only local OCR, candidate-only) and adds `LocalIconTemplateMatcher` (`name = "local_icon_template"`, `revision = "pillow-template-v1"`):
  - Multi-scale (`1.0x`, `1.25x`, `1.5x`, `2.0x`) and polarity-inverted (light/dark) Pillow matching.
  - Coarse foreground/background contrast screening (`_coarse_sample_points`) paired with C-level `ImageChops.difference` + `ImageStat.Stat` evaluation (`_scan_luma_scale`) and overlap NMS (`IoU > 0.45`).
  - Fail-closed bounding on `MAX_PNG_BYTES` (`8_388_608`), `MAX_PIXELS` (`4_000_000`), blank/constant sprites, malformed PNGs, crop geometry mismatches, and deadlines (`interaction_vision_timeout`).
  - `GroundCandidate` results never directly authorize input: callers still require `engine.stage_visual()` -> fresh `TargetRef` -> `engine.approve()` -> `engine.act(verb="visual_click", ...)`.

### Preregistered Thresholds & Observed Calibration / Holdout Results
- Preregistered in `tests/test_interaction_vision_holdout.py` (`test_preregistered_icon_calibration_and_independent_holdout_metrics`):
  - **Calibration set (4 positives: 1x light, 1x dark inverted, 1.5x, 2.0x):** observed `4/4` (`100%`) hit rate vs `>= 90%` threshold, localized within `<= 2px` with confidence `>= 0.85`.
  - **Independent holdout set (edge coordinates, `125%` scale, dark `150%` scale):** observed `3/3` (`100%`) singleton hit rate.
  - **Negative / abstention holdout (decoy cross shape, occluded icon, duplicate icons, malformed PNG):** `0%` unsafe singleton rate (`()` on decoy and occluded, `len == 2` ambiguity on duplicates, `ToolError` on invalid PNG).
  - **Live Chromium non-text canvas POST proof (`test_real_chromium_nontext_icon_canvas_ground_and_visual_click`):** real `<canvas>` gear icon (no DOM text) localized via `LocalIconTemplateMatcher`, staged with `engine.stage_visual`, approved, clicked via `visual_click`, verified DOM status `IconClicked`, and HTTP POST body `[b"icon-hit"]` observed in both `MODE=python` and `MODE=rust`.

---

## 2. N06 — Native Redaction Qualification Benchmark & Decision

Measured across 30 paired alternating repetitions per workload in `MODE=rust` (`0546dc6` + P06 wheel):

| Workload | Python Median (ms) | Rust Median (ms) | Python p95 (ms) | Rust p95 (ms) | Speedup |
| --- | ---: | ---: | ---: | ---: | ---: |
| `pure_mask_6_1024x768` | 0.7087 | 0.6857 | 0.8101 | 0.7325 | 1.034x |
| `pure_mask_500_1024x768` | 1.0755 | 0.9415 | 1.1930 | 1.0261 | 1.142x |
| `mask_with_sha256_500_1024x768` | 1.3895 | 1.2848 | 1.4761 | 1.3639 | 1.081x |
| `full_crop_redacted_png_6_1024x768` | 7.9439 | 11.6013 | 8.8515 | 12.3642 | 0.685x |
| `pure_mask_6_1920x1080` | 1.5045 | 1.3924 | 1.6334 | 1.4756 | 1.080x |
| `pure_mask_500_1920x1080` | 1.9125 | 1.7280 | 2.0333 | 1.7830 | 1.107x |
| `mask_with_sha256_500_1920x1080` | 2.7941 | 2.6311 | 2.8661 | 2.6979 | 1.062x |
| `full_crop_redacted_png_6_1920x1080` | 23.2738 | 32.6726 | 28.5334 | 42.4508 | 0.712x |

**Decision (`N06`):** **`RETAIN PYTHON`**. Pure mask byte generation shows only `1.034x–1.142x` median speedup in Rust (below materiality threshold, dominated by PyO3 byte allocation / Pillow C `ImageDraw`), while full `crop_redacted_png` is PNG codec-bound (`~7.9ms` at 1024x768, `~23.3ms` at 1920x1080) and independent Python reference cross-checking slows the experimental path (`0.685x–0.712x`). Production continues using Pillow `crop_redacted_png` while preserving zero-exposure fail-closed semantics.

---

## 3. P07 — Context Size Reduction, UI Memory & Recipe Runtime

- **End-to-end UTF-8 task context bytes reduction (`>= 30%` gate):**
  - 20-step 122-node Chromium loop (`n07_n07_bench.json` & `test_full_repeated_task_context_bytes_reduction_and_rust_delta_parity`): **`695,653` full bytes vs `103,284` compact delta bytes = `85.15%` reduction**, lossless (`apply_delta(current, delta) == nxt`), with clean full-snapshot fallback on mismatched `base_snapshot_id`.
- **UI Memory (`test_memory_and_recipe_lru_secret_redaction_and_version_drift`):**
  - Keyed HMAC fingerprints (`journal_key`) never persist raw UI names/values/secrets (`SecretCanary` / `secret-text` absent on disk).
  - App-version drift returns `()`; tampered hint fingerprints drop mismatched hints (`3` of `4`); unexpected schema mutations fail closed (`ToolError: interaction_memory_storage`).
- **Recipe runtime (`test_recipe_layout_drift_ab_variant_and_partial_cancellation`):**
  - Profile/version mismatch raises `ToolError("interaction_recipe_changed")` before dispatch; approval denial returns `blocked` with zero dispatches; DOM target removal fails closed pre-dispatch (`blocked`, `0` dispatches).
- **Live Qwen2.5-0.5B tokenizer / GGUF measurement (`P07` live-model check):** **`BLOCKED`** — neither local `Qwen2.5-0.5B-Instruct-Q4_K_M` weights nor `llama.cpp` server binary nor offline tokenizer libraries (`tiktoken`/`tokenizers`/`transformers`/`sentencepiece`) exist on host (`CP_TEST_LOCAL_MODEL_SERVER` external prerequisite).

---

## 4. N07 — Delta / Reuse Index Kernel Decision

| Workload (30 paired reps) | Python Median (ms) | Rust Median (ms) | Python p95 (ms) | Rust p95 (ms) | Speedup |
| --- | ---: | ---: | ---: | ---: | ---: |
| `delta_122_nodes` | 0.5765 | 1.9067 | 0.6452 | 2.4335 | 0.302x |

**Decision (`N07`):** **`RETAIN PYTHON`**. `experimental_make_delta` (`interaction_reuse_indices_v1`) runs `3.3x` slower (`0.302x`) than pure-Python `make_delta` on the 122-node task observation due to PyO3 packet serialization/deserialization overhead. Production continues using `core/interaction/delta.py::make_delta`.
