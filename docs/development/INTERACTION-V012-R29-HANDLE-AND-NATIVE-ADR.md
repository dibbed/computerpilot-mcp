# ADR: ComputerPilot v0.12.0 R29 Native Kernel Disposition & Soak/Handle Audit

**Date:** 2026-12-10
**Scope:** `feat/unified-interaction-v012` (`0546dc6f` + R29 working changes)
**Evidence Root:** [n00_n09_r29_paired_profile.json](../benchmarks/evidence/2026-12-10-r29-native-batch-and-vision/n00_n09_r29_paired_profile.json) and [handle_diagnostic.json](../benchmarks/evidence/2026-12-10-p09-handle-r28/handle_diagnostic.json)

---

## 1. Per-Kernel Ship / Retain-Python Disposition (`N00`–`N09`)

Evaluated on `computerpilot_native` (`0.1.0`, `.pyd` SHA-256 `3bcf3b953772dbc225db21c37763c868940689e4c5cd760dbe178b839ff6c044`, Windows 10 x64, Python `3.12.8`) across:
- **Isolated cold subprocess probes** (`17` fresh interpreter processes measuring module import, first-call latency, CPU time, and RSS delta)
- **30 alternating warm pairs** after 3 warmups (`py -> rs` / `rs -> py` alternation) with full differential parity verification (`python == rust` on every sample) and explicit attribution between Python packet serialization and Rust FFI kernel execution
- **Realistic headless Chromium workload** (`n = 242` observed DOM controls on loopback HTML fixture)

### 1.1 Cold Startup Cost

- Isolated `.pyd` wheel + candidate kernel import: **`32.186 ms`**, **`+4,399,104` bytes RSS (`+4.20 MiB`)**.
- Cold first-call latency (Python vs Rust candidate):
  - `changed_bytes` (shipped v1): `1.531 ms`
  - `scan_json_depth_utf8` (shipped v1): `1.596 ms`
  - `exact_match`: Python `0.242 ms` vs Rust `4.840 ms`
  - `batch_matches` (10 queries, 500 nodes): Python `2.396 ms` vs Rust `4.772 ms`
  - `page_observation`: Python `0.319 ms` vs Rust `4.865 ms`
  - `make_delta`: Python `2.762 ms` vs Rust `9.964 ms`
  - `clip_rectangles` (100 rows): Python `0.144 ms` vs Rust `2.256 ms`
  - `transform_rectangles` (100 rows): Python `0.234 ms` vs Rust `2.232 ms`
  - `redaction_mask` (320x200): Python `1.232 ms` vs Rust `1.946 ms`

### 1.2 Warm 30-Rep Paired Results & Decisions

| Symbol / Wrapper | Workload | Python `p50` (`p95`) | Rust `p50` (`p95`) | Speedup (`p50`) | Attribution (`py_serialize` / `rust_ffi` `p50`) | Decision |
|---|---|---:|---:|---:|---|---|
| `changed_bytes` (ABI v1) | 64 KB byte scan | `2.245 ms` (`2.350`) | `0.007 ms` (`0.009`) | **+99.71%** | Pure byte slice | **SHIPPED (ABI v1)** |
| `scan_json_depth_utf8` (ABI v1) | ~70 KB JSON depth | `0.410 ms` (`0.688`) | `0.032 ms` (`0.035`) | **+92.22%** | Pure UTF-8 slice | **SHIPPED (ABI v1)** |
| `interaction_match_indices_v1` / `experimental_exact_matches` | `n=1000` single query | `0.406 ms` (`0.437`) | `6.270 ms` (`6.529`) | **-1442.73%** | `6.210 ms` / `0.052 ms` | **RETAIN PYTHON** |
| `interaction_match_indices_v1` / `experimental_exact_matches` | `n=5000` single query | `2.048 ms` (`3.845`) | `32.222 ms` (`51.569`) | **-1473.15%** | `32.311 ms` / `0.261 ms` | **RETAIN PYTHON** |
| `experimental_page_observation` (`query.py` path) | `n=1000` | `0.433 ms` (`0.497`) | `6.275 ms` (`6.555`) | **-1349.26%** | `6.195 ms` / `0.054 ms` | **RETAIN PYTHON** |
| `experimental_page_observation` (`query.py` path) | `n=5000` | `2.085 ms` (`2.197`) | `32.132 ms` (`33.113`) | **-1440.80%** | `31.534 ms` / `0.259 ms` | **RETAIN PYTHON** |
| `experimental_page_observation` (Chromium DOM) | `n=242` live DOM | `0.118 ms` (`0.130`) | `1.129 ms` (`1.407`) | **-856.20%** | Single-query serialized copy | **RETAIN PYTHON** |
| `interaction_reuse_indices_v1` / `experimental_make_delta` | `n=1000` rotated+edits | `4.888 ms` (`5.128`) | `16.629 ms` (`16.983`) | **-240.21%** | `12.523 ms` / `0.156 ms` | **RETAIN PYTHON** |
| `interaction_reuse_indices_v1` / `experimental_make_delta` | `n=5000` rotated+edits | `28.072 ms` (`38.791`) | `88.097 ms` (`117.727`) | **-213.82%** | `64.855 ms` / `0.811 ms` | **RETAIN PYTHON** |
| `experimental_make_delta` (Chromium DOM) | `n=242` (`90.58%` byte red.) | `1.184 ms` (`1.430`) | `3.626 ms` (`4.332`) | **-206.39%** | `2.556 ms` / `0.039 ms` | **RETAIN PYTHON** |
| `interaction_batch_indices_v1` / `experimental_batch_matches` | `n=100`, `25` queries | `1.057 ms` (`1.110`) | `0.730 ms` (`1.054`) | **+30.90%** | `0.670 ms` / `0.031 ms` | **RETAIN PYTHON (experimental)** |
| `interaction_batch_indices_v1` / `experimental_batch_matches` | `n=1000`, `25` queries | `10.105 ms` (`10.386`) | `6.484 ms` (`6.734`) | **+35.84%** | `6.222 ms` / `0.224 ms` | **RETAIN PYTHON (experimental)** |
| `interaction_batch_indices_v1` / `experimental_batch_matches` | `n=5000`, `25` queries | `50.038 ms` (`51.067`) | `33.119 ms` (`33.960`) | **+33.81%** | `31.740 ms` / `1.154 ms` | **RETAIN PYTHON (experimental)** |
| `interaction_batch_indices_v1` (Chromium DOM) | `n=242`, `25` queries | `2.545 ms` (`3.629`) | `1.220 ms` (`2.031`) | **+52.06%** | `1.137 ms` / `0.063 ms` | **RETAIN PYTHON (experimental)** |
| `interaction_clip_rects_v1` | `500` rects | `0.644 ms` (`0.679`) | `1.010 ms` (`1.217`) | **-56.91%** | `0.111 ms` / `0.039 ms` (+boxing) | **RETAIN PYTHON** |
| `interaction_transform_rects_v1` | `500` rects | `1.056 ms` (`1.086`) | `1.278 ms` (`1.414`) | **-20.98%** | `0.104 ms` / `0.046 ms` (+boxing) | **RETAIN PYTHON** |
| `interaction_redaction_mask_v1` | `640x480`, `10` masks | `0.047 ms` (`0.052`) | `0.151 ms` (`0.164`) | **-221.51%** | `0.008 ms` / `0.140 ms` (+bytes copy) | **RETAIN PYTHON** |

### 1.3 Root Architectural Reason for Retaining Python on All 6 Candidate Kernels

Across `match`, `page_observation`, `make_delta`, `clip`, `transform`, and `redaction_mask`, Rust FFI kernel computation takes only `0.031 ms`–`0.811 ms`, while Python-side binary packet serialization (`match_packet`, `reuse_packet`, `struct.pack`) and result object marshalling consume **`85%`–`99%` of total call latency**. Only `interaction_batch_indices_v1` shows a warm wall-time gain (`+30.9%` at `n=100`, `+35.84%` at `n=1000`, `+33.81%` at `n=5000`, `+52.06%` on `242`-node Chromium DOM across `25` simultaneous locators on one unchanged snapshot) by amortizing `_node_bytes` serialization once over `Q=25` queries. However:
1. Production `find()` / `query_page()` paths issue single-locator calls (`-856%` to `-1473%` regression under Rust FFI), not 25-query batches per snapshot.
2. Adding dual production dispatch paths saves at most ~`1.3 ms` on a hypothetical 25-locator batch inside `20–80 ms` browser observation latency while increasing cold startup (`+32.2 ms` wheel import / `4.77 ms` cold call) and surface complexity.

Therefore, **v0.12.0 ships only `changed_bytes` and `scan_json_depth_utf8` in active production execution**; all 6 experimental `interaction_*_v1` kernels remain opt-in test/benchmark-only candidates and Python remains authoritative in production.

---

## 2. Honest Correction of R28 Handle-Growth Wording

Prior R28 notes suggested a potential Chromium handle leak (`~738.86/hr` in Python mode, `~685.55/hr` in Rust mode) extrapolated from short tests. Direct inspection of [handle_diagnostic.json](../benchmarks/evidence/2026-12-10-p09-handle-r28/handle_diagnostic.json) establishes:
1. **`ffi_500_calls`**: Root process handles stayed strictly flat (`198 -> 198`, `root_handle_delta = 0`), disproving any FFI handle leak in `computerpilot_native`.
2. **`browser_python` (80 cycles over `16.406 s`)**: `root_h` remained flat (`266 -> 266`, `0.0/hr` slope). `child_h` stepped once from `1755` (cycle `10`, `2.11 s`) to `1760` (cycle `20`, `4.141 s`) and remained **identical at `1760` across all remaining samples (`cycle 20, 30, 40, 50, 60, 70, 80`)**, returning to `child_h = 0, children = 0, root_h = 256` after close.
3. **`browser_rust` (80 cycles over `17.266 s`)**: `root_h` remained flat (`266 -> 266`, `0.0/hr` slope). `child_h` stepped once from `1760` (cycle `10`, `2.172 s`) to `1765` (cycle `20`, `4.219 s`) and remained **identical at `1765` across all remaining samples (`cycle 20..80`)**, returning to `child_h = 0, children = 0, root_h = 256` after close.

**Conclusion:** R28's `~739/hr` and `~686/hr` slope numbers were mathematical artifacts of extrapolating a single `+5` Chromium subprocess warmup handle delta between cycle `10` and cycle `20` over ~`16.4–17.3` seconds (`+5 / 0.0046 hr`), NOT continuous handle growth. They neither prove nor disprove multi-hour leak absence; multi-hour (`1h`, `24h`, `72h`) leak absence requires dedicated-host continuous soak execution.

---

## 3. Audit of `scripts/interaction_continuous_soak.py` & `scripts/interaction_soak_evidence.py`

Verified invariants and explicit limitations:
- **ActionGate bound alignment**: `ActionGate` enforces `len(self._approvals) + len(self._receipts) >= 1024` ([actions.py](../../core/interaction/actions.py#L261-L263)). `interaction_continuous_soak.py` schedules `MAX_CYCLES = 200` × `4` actions/cycle = `800` verified actions (`< 1024`), avoiding ring/gate saturation without weakening the production gate.
- **Root vs Child Attribution (`resource_schema = 2`)**: `interaction_soak_evidence.py` enforces split attribution keys (`root_rss_bytes`, `root_handles`, `root_cpu_seconds`, `tree_rss_bytes`, `children`, `threads`, `tree_handles`, `tree_cpu_seconds`) across every sample and rejects partial schemas.
- **Clock & Continuity Validation**: Enforces finite non-negative numbers, continuous heartbeat gaps `<= 3 * HEARTBEAT_SECONDS`, wall/monotonic agreement (`<= 5 s` per sample, `<= 30 s` completion), `cleanup is True`, `new_child_generations == 0`, and explicitly outputs `release_approved: False` / `independent_review_required: True`.

---

## 4. Remaining Unqualified / Blocked Gates (`P07`, `Desktop/UIA`, `1h/24h/72h Soak`)

The following cannot be satisfied on this shared interactive checkout host and remain **`BLOCKED`**:
1. **`P07` Live Local Model (`Qwen2.5-0.5B-Instruct-Q4_K_M` / `llama.cpp`)**: Neither the quantized GGUF model nor `llama.cpp` server binary is installed locally; live model proposal checks remain skipped (`Requires local model`), while fail-closed loopback HTTP `LocalModelProgramPlanner` schema/consent/rejection tests pass.
2. **Desktop / WinForms / UIA / Physical & Visual Desktop (`desktop` group = 20 cases, `cross_app` group = 10 cases, UIA COM soak)**: Requires `--dedicated-windows-host` desktop session (`explorer.exe`, Notepad, compiled WinForms fixture).
3. **1h / 24h / 72h Continuous Dedicated-Host Soak (`python` and `rust`)**: Requires uninterrupted dedicated-host runs via `scripts/interaction_continuous_soak.py` and validation via `scripts/interaction_soak_evidence.py`.
