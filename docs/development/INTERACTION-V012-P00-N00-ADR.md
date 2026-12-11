# R28 P00/N00 Measurement, Attribution, and Initial Per-Kernel Decision ADR

**Candidate Head Measured:** `0546dc6f9253c3b0973ce1085d846a849266b53c` (clean detached snapshot)
**Loaded Native Binary:** `computerpilot_native` `0.1.0` (`abi3-py311`), binary SHA-256 `3bcf3b953772dbc225db21c37763c868940689e4c5cd760dbe178b839ff6c044`, wheel archive SHA-256 `ba6fb59b9908fb97da3fce39b69b4bedead51a00c27cd7811281ace9179233c6`
**Host / Interpreter:** Windows 10 `10.0.19045-SP0`, 8 logical CPUs, CPython `3.12.8`, Playwright `1.65.3` (Chromium `159.0.8154.6`), `uiautomation 2.0.29`, `PyO3 0.30.1` (`Native.7` compliant: zero `unsafe` in interaction kernels, locked crates).
**Evidence Directory:** `docs/benchmarks/evidence/2026-12-10-p00-n00-r28/`

---

## 1. Architecture, Profile Catalogs, and Cold Startup (`P00.1`, `P00.2`)

- **Router & Execution Flow:** `core/execution_router.py` classifies static intents without enabling `RouteClass.VISUAL_DESKTOP` in production (`visual_desktop` stays disabled pending P06). Live interaction surfaces isolate state under per-surface locks ordered deterministically by `surface.surface_id` (`first.lock, second.lock` in `InteractionEngine`) and enforce `OperationRecoveryJournal` dispatch barriers (`OPERATION_RECOVERY`).
- **Startup `--check` latency (fresh process):**
  - Default `full` profile (`157` tools): `2606.22 ms`, `unique_tool_names: true`
  - Preview enabled (`MCP_INTERACTION_PREVIEW=1`, `165` tools): `2730.97 ms`, `unique_tool_names: true`
- **Profile Catalog & Schema Size Budget (`0546dc6`):**

| Profile | Tool Count | Total Catalog Bytes | Input Schema Bytes | Output Schema Bytes | Mutating Interaction Preview |
|---|---:|---:|---:|---:|---|
| `full` (default) | 157 | 236,019 | 133,762 | 46,433 | Disabled |
| `full` + `MCP_INTERACTION_PREVIEW=1` | 165 | 261,045 | 155,146 | 47,134 | Enabled (explicit host review) |
| `coding_core` | 44 | 87,261 | 37,851 | 33,753 | Disabled |
| `read_batch` | 7 | 14,776 | 4,704 | 7,584 | Disabled |
| `observer` | 9 | 18,000 | 6,200 | 8,663 | Denied |

## 2. Dependency & Crate Provenance (`P00.3`, `N00.3`)

- **Python dependencies (isolated `.venv`, Python 3.12.8):** `mcp==2.2.0` (MIT), `pydantic==2.14.4` (MIT), `playwright==1.65.3` (Apache-2.0), `uiautomation==2.0.29` (Apache 2.0), `psutil==7.2.2` (BSD-3-Clause), `pillow==13.0.0` (MIT-CMU), `uvicorn==0.56.0` (BSD-3-Clause), `anyio==4.16.0` (MIT), `pywin32==312` (PSF), `cryptography==51.0.1` (Apache-2.0 OR BSD-3-Clause).
- **Rust crates (`native/Cargo.lock`):** `pyo3==0.30.1` (+ `pyo3-build-config`, `pyo3-ffi`, `pyo3-macros`, `pyo3-macros-backend`), `heck==0.5.0`, `libc==0.2.191`, `once_cell==1.21.4`, `portable-atomic==1.15.0`, `proc-macro2==1.0.107`, `quote==1.0.47`, `syn==3.0.10`, `target-lexicon==0.13.6`, `unicode-ident==1.0.27`. Note: no third-party MCP runtime added; local model weights (`Qwen2.5-0.5B-Instruct-Q4_K_M` GGUF) and `llama.cpp` b6500 are not present locally (opt-in only; never auto-downloaded).

## 3. Clean `0546dc6` Paired Benchmarks (`P00.4`, `N00.1`, `N00.2`)

### A. Legacy Primitives Regression Check (`scripts/interaction_profile.py`, 30 warm reps)
- `legacy_changed_bytes` (262,144 B x 2): Python p95 `12.6111 ms` vs Rust p95 `0.0555 ms` (**99.6% reduction**, `227x` speedup).
- `legacy_json_depth` (1,000-element nested UTF-8): Python p95 `3.6304 ms` vs Rust p95 `0.0838 ms` (**97.7% reduction**, `43x` speedup).
- Observation data paths (`make_delta` / `apply_delta` / `query_page` / Pydantic JSON, `100 / 1,000 / 5,000` nodes): at 5,000 nodes (`1,250,437 B` full -> `237,084 B` delta = `-81.0%`), `query_page` p95 `4.742 ms`, `make_delta` p95 `46.008 ms`, `validate_json` p95 `20.475 ms`.

### B. Synthetic Candidate vs Python (`scripts/interaction_native_candidate_profile.py`, 30 reps + FFI conversion)

| Kernel / Workload | Size `n` | Python p50 / p95 (ms) | Candidate p50 / p95 (ms) | Packet Encode p95 (ms) | FFI Call p95 (ms) | p95 Delta |
|---|---:|---:|---:|---:|---:|---:|
| `exact_locator` | 100 | 0.041 / 0.054 | 0.547 / 0.719 | 0.699 | 0.005 | -1234.3% |
| `exact_locator` | 1000 | 0.393 / 0.476 | 5.507 / 11.514 | 11.065 | 0.040 | -2320.9% |
| `exact_locator` | 5000 | 1.958 / 2.764 | 31.220 / 38.026 | 36.308 | 0.199 | -1276.0% |
| `batch_index` (~23 queries) | 100 | 0.911 / 0.980 | 0.671 / 1.229 | 0.610 | 0.042 | -25.4% |
| `batch_index` | 1000 | 8.839 / 11.805 | 6.448 / 13.428 | 15.399 | 0.270 | -13.7% |
| `batch_index` | 5000 | 47.028 / 50.734 | 34.885 / 37.884 | 36.911 | 0.987 | **+25.3%** |
| `query_page` | 5000 | 2.141 / 2.996 | 34.838 / 51.809 | — | — | -1629.5% |
| `snapshot_delta_roundtrip` | 5000 | 85.037 / 108.865 | 172.755 / 231.528 | 112.021 | 0.976 | -112.7% |
| `geometry_intersections` | 5000 | 9.762 / 15.275 | 13.089 / 23.397 | — | — | -53.2% |
| `geometry_transform` | 5000 | 11.916 / 18.347 | 17.358 / 40.292 | — | — | -119.6% |
| `redaction_mask` (1024x768 + SHA-256) | 1000 | 2.282 / 3.047 | 1.908 / 2.657 | — | — | **+12.8%** |

### C. Live Real Headless Browser Workloads (30 Paired Reps on `0546dc6`)
- **Legacy vs Unified Browser (`interaction_benchmark.py`, 30 alternating pairs):**
  - Legacy Playwright: `open_observe` p50 `70.47 ms` (p95 `78.35 ms`), `act_verify` p50 `85.15 ms` (p95 `101.71 ms`), total p50 `167.64 ms` (p95 `188.19 ms`), tree RSS p95 `388.5 MB`.
  - Unified Interaction Engine: `open_observe` p50 `69.30 ms` (p95 `78.27 ms`), `act_verify` p50 `398.16 ms` (p95 `496.59 ms`), total p50 `481.41 ms` (p95 `578.57 ms`), tree RSS p95 `394.6 MB`.
- **Stage Attribution (5 warm headless Browser pairs, `total ~453-528 ms`):**
  - `open` (Chromium page + navigation): `59.2 - 71.7 ms` (~13%)
  - `observe` (2 full DOM snapshot JS evaluations): `8.4 - 11.6 ms` (~2%)
  - `find` + `prepare` (2 locator resolutions + Playwright `count`/`element_handle`/ancestry): `44.9 - 57.2 ms` (~10%)
  - `act(fill)` + `act(click)` (journal barrier + Playwright `fill`/`click`/stable `check_expected`): `330 - 387 ms` (~73%)
  - `close`: `2.9 - 3.4 ms` (<1%)
- **Live Browser Python vs Rust Candidate (`interaction_native_live_profile.py --workload browser --candidate all-context`, 30 warm pairs):**
  - Reference (Python): `total_ms` p50 `528.66 ms` / p95 `617.10 ms`, `context_ns` p50 `3.23 ms` / p95 `3.94 ms`, peak RSS p95 `435.9 MB`, event loop lag p95 `0.0 ms`.
  - Candidate (`all-context`): `total_ms` p50 `533.37 ms` / p95 `740.86 ms`, `context_ns` p50 `3.73 ms` / p95 `4.88 ms`, peak RSS p95 `438.1 MB`, event loop lag p95 `0.0 ms`.
  - Context computation is `< 1%` of total task time; Rust candidate packet encoding adds latency and loses on both p50 and p95.
- **Desktop / UIA COM Attribution Note (`N00.2`, `N04.1`):** Live interactive WinForms measurements on this candidate are held `BLOCKED` pending dedicated medium-integrity interactive VM (historical clean baseline `interaction-r14-desktop-bench.json` & R24 `4cbfb9c4`: Desktop cold `7481.98 / 7512.12 ms`, warm `6671.71 / 6769.47 ms`). Structurally in `tools/desktop/uia.py`, `NativeUIABackend._cached_semantic_reader` collapses 6-10 per-node COM property accessors into 1 `BuildUpdatedCache(CacheRequest)` call (`TreeScope_Element=1, AutomationElementMode=0`), measured separately in N04.

## 4. Ranked Hotspot Table & Initial Kernel ADR (`N00.4`)

| Rank | Hotspot | Measured Share / Time | Root Cause | Decision (Gate: `>=10%` p95 OR `>=10%` CPU/RSS w/ `<=5%` p95 regression) |
|---:|---|---|---|---|
| 1 | Playwright DOM `fill`/`click`/actionability + stable verification waits | ~73% (~340 ms / Browser task) | Cross-process CDP/DOM I/O & stability polling | **NO RUST** — IO/browser wait bound; optimize verification waits only without weakening stability |
| 2 | Python packet encoding across PyO3 boundary (`match`/`reuse` packets) | `36.31 ms` (`match`), `112.02 ms` (`reuse`) at `n=5000` | Marshaling thousands of Pydantic `UINode`s into byte packets exceeds pure-Rust compute (`0.2-1.0 ms`) | **RETAIN PYTHON** for `interaction_match_indices_v1` & `interaction_reuse_indices_v1` (live browser p95 regressed `617 -> 741 ms`) |
| 3 | Python Pydantic snapshot serialization/validation at `n=5000` | `4.82 ms` serialize, `20.48 ms` validate | Python object graph validation | **RETAIN PYTHON** (`query_page` native candidate regressed `-1629.5%`) |
| 4 | UIA per-node COM property accessors (`Name`/`AutomationId`/etc.) | Historical UIA Desktop warm `~6.7 s` (`>90%` COM + worker IPC) | Multiple cross-apartment COM round trips per UI node | **EVALUATE N04 CACHE** via `CacheRequest` (`BuildUpdatedCache`) rather than COM rewrite in Rust |
| 5 | Multi-locator batch matching at large tree (`n=5000`, `23` queries) | `50.73 ms` -> `37.88 ms` (`+25.3%` synthetic) | Packet encoding amortizes over many queries only at large `n` | **CANDIDATE (DEFER TO N03)**: slower at `n<=1000` (`-25.4%`/`-13.7%`); measure real corpus batch workload in N03 before shipping |
| 6 | Scoped pixel redaction mask (`interaction_redaction_mask_v1`) | `3.05 ms` -> `2.66 ms` (`+12.8%` at `n=1000` w/ SHA-256) | Tight rectangular byte masking | **CANDIDATE (DEFER TO N06)**: benchmark mask buffer without SHA-256 dominance inside Pillow pipeline in N06 |
| 7 | Legacy primitives (`changed_bytes`, `scan_json_depth_utf8`) | `12.61ms->0.056ms`, `3.63ms->0.084ms` | Direct bytes-buffer zero-serialization FFI | **SHIPPED / RETAINED** |
| 8 | Geometry `clip` & `transform` rectangles | `-53.2%` & `-119.6%` at `n=5000` | Tuple marshaling exceeds cheap float/int math in Python | **RETAIN PYTHON** (`interaction_clip_rects_v1` & `interaction_transform_rects_v1`) |
