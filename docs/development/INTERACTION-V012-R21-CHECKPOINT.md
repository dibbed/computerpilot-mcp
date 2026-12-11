# R21 checkpoint (2026-12-10)

Not a release approval. Main and the live runtime remain unchanged.

## Evidence
- R19/R20 source checkpoint: f904bdef9a024e5434597a50f9914ae8a58bed99.
- Pinned Rust formatting and Clippy corrections: 25299b64169ef524c4a695822cf60ff99e3d9e50 and 07fa952dc391e2d601ff02db1f8a04db03078876.
- Native CI run 48439593022: Linux AMD64 and ARM64 passed all acceptance steps; Windows wheel built, but the remaining CI run was cancelled. Fresh Windows wheel installed in isolated directory, SHA256 b442f224ff4e81f2e54bf976965be08330b8028932c359b06082e25030ae75bf. Local Rust differential and legacy tests: 191 passed, 6 candidate capabilities available for qualification.
- Scoped read-only Explorer and console-reviewed host: 73025dca18d93cfcb7fa707e89f0f6a480f678e0. Explorer contract tests use mock folder views; actual Explorer, Telegram and ChatGPT external acceptance remains untested. Owned Chromium-to-WinForms goal with owner-bound lookup verified. UIA masked-edit review corrected without exposing edit values or bypassing password preparation checks.
- Exact clean source job 5891acbb3f4f4591906d2df078f08290: Python 395 passed/394 skipped; Rust 557 passed/232 skipped; actual owned fixture suites 5 passed per backend.
- CI 48442072269 failed complexity budget (three functions). Refactor separated registration, switch preparation and dispatch finalization without changing gate thresholds. Job 6b1b459d27c842b1bc568c0960d723a1: Ruff passed, Mypy 531 files, complexity 0 regressions, same contract counts, actual fixture suites 5 passed per backend. Tested working tree includes the refactor; fresh CI required.
- Packaging smoke, platform release validation, PyPI/MCPB clean installation passed on 73025dc; not approval for later changes or v0.12.0 publication.

## Performance
Linux AMD64 CI artifact 16351417178, source 07fa952, 30 paired iterations including conversion, 21 synthetic comparisons with parity. At 5000 items P95 ms (Python vs Rust): exact locator 2.4458 vs 27.7525; batch index 53.7972 vs 31.7719; query page 2.3789 vs 28.7602; delta roundtrip 92.1562 vs 149.7066; intersections 10.6341 vs 12.7252; transform 10.3385 vs 13.2996; mask 5.0043 vs 3.7305. Batch and mask promising; no new candidate activated in production. Real workload and per-kernel CPU/RSS qualification still required. Historical Context reduction belongs to R17/R18 source, not a new R21 measurement.

## Release blockers
Full current-source CI, formal 60-scenario/180-repeat acceptance, dedicated foreground and real external account scenarios, real-workload performance, complete security/stress/leak testing and actual continuous 1/24/72h soak. No skip, cancelled run, synthetic fixture or previous revision is counted as a formal pass. No merge, version bump, publish or live service restart.
