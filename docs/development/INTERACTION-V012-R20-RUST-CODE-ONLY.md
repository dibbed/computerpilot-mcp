# R20 Rust implementation-only checkpoint

Base branch: feat/unified-interaction-v012. R19 local changes preserved.
Operator instruction: write code first, do not build, execute tests, benchmarks, UI fixtures, or dispatch CI yet.

## Source inventory and architectural decisions

The original v0.12 Rust acceleration plan explicitly makes a native migration conditional on measured benefit. No new production native path is enabled by this checkpoint. Existing API_VERSION=1, changed_bytes, scan_json_depth_utf8, PyO3 0.30.1, abi3-py311, Maturin, dependency lock, managed loader and Python authority remain intact. No new crate, dependency, unsafe block, scheduler, actuator, filesystem, journal or networking capability was added to Rust.

| Plan | Implementation source | Qualification / outstanding decision |
| --- | --- | --- |
| N00 | scripts/interaction_native_candidate_profile.py; scripts/interaction_native_live_profile.py; existing interaction_profile and interaction_backend_benchmark | New candidate profiler includes 100/1000/5000 nodes, 30+ paired iterations, alternating order, raw timings, conversion and FFI cost, wheel binary hash and exact source. Live harness measures actual owned Browser/WinForms tasks, context bytes, parity and independent effects. Actual COM RPC, model wait, complete OS wait attribution and full workload profiling remain evidence gates. |
| N01 | core/native_acceleration.py, core/health_snapshot.py, native/src/lib.rs | Independent required revision for each of six candidate symbols. Old wheel remains compatible with its two original kernels. Explicit candidate requests fail on missing/incompatible revision; no post-execution fallback. Health is observational, never loads a wheel. |
| N03 | native/src/interaction.rs, core/interaction/native_candidates.py | Single exact locator matching; bounded 64-query posting index; preserved order, duplicate/ambiguity handling and field equality. Python creates packet-local equality tokens, so UI text and identifiers do not enter Rust. Shared bounded page projection. Python remains the only target-selection authority. No fuzzy auto-selection. |
| N04 | native/src/interaction/geometry.rs, core/interaction/geometry.py, tools/desktop/uia.py, tools/desktop/interaction_worker.py, tools/desktop/interaction_adapter.py | Half-open rectangle intersection and exact rational coordinate transforms including negative origins and rounding. Separate full/compact/element-only CacheRequest property acquisition comparison in existing isolated COM worker. Cache-only COM results never become actionable identities. Actual COM RPC reduction, DPI/overlay/focus-steal results and speed benefit unverified. No Rust COM rewrite without separate measured bottleneck and ADR. |
| N06 | native/src/interaction/image.rs, core/interaction/native_image_candidate.py | Bounded sweep-line redaction mask union, exact Python/Pillow reference. Only numeric geometry crosses FFI; no PNG/screenshot pixels. Candidate PNG qualification independently applies the Python mask and rejects any parity difference. PNG decode/encode and existing OCR/provider remain Python/native-library paths. No speculative resize/NMS rewrite. Real vision/holdout evidence remains required. |
| N07 | native/src/interaction.rs, core/interaction/native_candidates.py, core/interaction/query.py | Stable reuse candidate plus existing exact digest and reconstruction checks. Canonical full refresh on incompatible base, duplicate refs, truncation or revision gap remains Python. Candidate cannot grant authority. Actual total context bytes and token reduction still require evidence. |
| N09 | tests/test_interaction_native_candidates.py, tests/test_interaction_native_geometry.py, tests/test_interaction_native_bridge.py, tests/test_interaction_native_uia_cache.py, native Rust unit tests, .github/workflows/native-backend-acceptance.yml | Future Windows amd64 and Linux amd64/arm64 workflow includes new differential suites on 3.11 and 3.12 and candidate profile evidence; existing wheel provenance, legacy parity, clean installation and full tests retained. No CI dispatched. |

## Internal candidate contract (revision 1)

- interaction_match_indices_v1: one locator, at most 5,000 nodes, ordered indices.
- interaction_batch_indices_v1: at most 64 locators, 5,000 nodes, ordered posting intersections.
- interaction_reuse_indices_v1: two at-most-5,000-node observations, one optional old index per new node.
- interaction_clip_rects_v1: fixed-width signed LE rectangle pairs, at most 5,000 rows, optional half-open intersection.
- interaction_transform_rects_v1: fixed-width signed LE records, bounded exact rational scale, at most 5,000 rows.
- interaction_redaction_mask_v1: little-endian dimensions and clipped rectangles, at most 5,000 masks, 8,192 side and 4,000,000 pixels, exact binary mask plane.

The first three use bounded 16 MiB packets of packet-local equality tokens. Geometry uses bounded integer arithmetic and fixed-size records; image mask construction is bounded by pixels and mask count. All six release the GIL for pure computation, have no unsafe or OS authority, and validate limits and output structure. Candidate errors are not retried through Python. The real qualification harness uses sequential drained batches with a deadline; it never treats a timeout as a stopped native call.

## Deferred qualification requirements

All new source is unbuilt and unexecuted. Keep all candidates out of production until exact clean source and wheel pass parity, privacy, fault, cleanup, installation and live performance gates. In the actual final run build a fresh candidate wheel rather than reusing the historical wheel with the same package version. A missing per-kernel revision must fail explicitly. Use minimum 30 alternating measured pairs after warmup and independent real workload verification; no acceptance credit for a skip or uncertain result.

Performance gate remains at least 10% real p95 improvement or at least 10% CPU/peak-RSS reduction with no more than 5% p95 regression, and at most 10% legacy primitive regression. Context reduction at least 30% in comparable actual workload; byte counts are not token estimates. No synthetic benchmark qualifies a kernel by itself. Record a separate accept/reject ADR per kernel, including measured cost of tokenization/copy/FFI and alternatives. If a candidate does not qualify, retain the authoritative Python or existing library path. No dependency or package version bump, production enablement, push, merge, or release performed.

Current R19/R20 source may contain build, type, lint or runtime errors. No new test pass or measured benefit is claimed. Formal acceptance, real foreground/multi-DPI, external app and connector evidence, and soak gates are still open.


## Commands for the later validation phase (not executed here)

Use an immutable clean candidate revision and isolated development environment.
Build with the locked native/Cargo.toml and pinned Maturin. Install that exact
new wheel in an isolated environment, replacing any older same-version wheel.
Run the dedicated interaction candidate differential tests with explicit
CP_TEST_NATIVE_BACKEND=rust, and the complete Python-only suite with
CP_TEST_NATIVE_BACKEND=python. Run the synthetic candidate profiler with
--output native/dist/interaction-candidate-profile.json --repetitions 30.
Run interaction_native_live_profile separately for --candidate locator and
--candidate delta, both workloads, and fresh evidence directories; for Desktop
also require --dedicated-windows-host. All actual native workload execution
requires --execute-native. The combined context mode is diagnostic only.
Measure each other candidate's actual path independently before any activation;
synthetic geometry/mask and batch evidence alone is insufficient. Real app
DPI/geometry, provider and token/latency acceptance remain separate gates.
