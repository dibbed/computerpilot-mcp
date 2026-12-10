# Interaction v0.12.0 — Win32 Handle-Growth & Soak Diagnostic (`P09.5`)

**Date:** 2026-12-10
**Worktree:** `.worktrees/interaction-v012` (`feat/unified-interaction-v012`, base `0546dc6f9253c3b0973ce1085d846a849266b53c`)
**Raw Evidence:** [`handle_diagnostic.json`](../benchmarks/evidence/2026-12-10-p09-handle-r28/handle_diagnostic.json)
**Continuous Soak Gate (`P09.5`):** **`BLOCKED`** for 1h / 24h / 72h uninterrupted duration runs on a dedicated soak host.

---

## 1. Question Investigated

Earlier 300-second soak comparisons reported `tree_handles` slopes of `+29.3 handles/hr` in Rust mode versus `+1.3 handles/hr` in Python mode (`INTERACTION-V012-R26-CHECKPOINT.md`), raising the question of whether `computerpilot_native` (`PyO3 0.30.1`) FFI calls leak Win32 handles.

---

## 2. Isolated Measurements (`handle_diagnostic.json`)

### Part A — Pure `computerpilot_native` FFI Calls (`500` iterations)
- Invoked `native_kernels().changed_bytes(...)` (`65,536` bytes x 2) and `native_kernels().scan_json_depth_utf8(...)` `500` times followed by `gc.collect()`:
  - `root_h` before: `198` (`child_h`: `0`)
  - `root_h` after: `198` (`child_h`: `0`)
  - **`root_handle_delta = 0`**

### Part B — Live Headless Chromium Cycles (`80` warm `observe -> find -> approve -> act` cycles)

| Metric | `browser_python` | `browser_rust` (with `experimental_batch_matches` + `experimental_make_delta` per cycle) |
| --- | ---: | ---: |
| `root_h` (cycles `10 -> 80`) | `266 -> 266` | `266 -> 266` |
| `root_handles_delta` | **`0`** | **`0`** |
| `root_handles_slope_per_hr` | **`0.0`** | **`0.0`** |
| `child_h` (cycles `10 -> 80`, `5` Chromium child procs) | `1755 -> 1760` | `1760 -> 1765` |
| `child_h` plateau (`cycles 20..80`) | `1760` flat across cycles `20..80` | `1765` flat across cycles `20..80` |
| `child_handles_delta` | `+5` | `+5` |
| Post-`engine.close()` (`root_h` / `child_h` / `children`) | `256 / 0 / 0` | `256 / 0 / 0` |

---

## 3. Root Cause & Finding

1. `computerpilot_native` FFI execution leaks **zero OS handles** (`root_handle_delta = 0` over 500 standalone FFI calls and `root_handles_slope_per_hr = 0.0` across 80 live cycles).
2. In both Python and Rust live Chromium runs, child-process handles settle on warm-up (`+5` handles between cycle `10` and `20`) and remain **completely flat from cycle `20` through `80`** (`1760` flat in Python; `1765` flat in Rust), dropping cleanly to `0` child processes / `0` child handles (`root_h = 256`) on `engine.close()`.
3. The short-window `+29.3 handles/hr` tree-handle figure in R26 reflects `scripts/interaction_continuous_soak.py` regressing aggregate Chromium child-tree warmup/cache fluctuations over a short 300s window rather than a Rust FFI handle leak. Long-duration 1h / 24h / 72h continuous leak absence remains unverified (`BLOCKED`) until run on a dedicated soak host.
