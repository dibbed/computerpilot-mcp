# Interaction v0.12 R18 development checkpoint

## Verified evidence, not release acceptance

Exact source 855d4fa468e856fcce03a4eb669756d1c502b2e0, clean before and after each backend: Python 150/150 (585.22 s), Rust 150/150 (588.68 s), zero failures, errors or skips. 50 distinct independently reset development scenarios per backend; pinned real Qwen model used for three goal cases in each. Original aggregate source fingerprint d57b2fda5c0e12503d1124f58fcab0164e135f3a8eedc62330d7a8ca06895f3d; 548 files. Manifest fingerprint 859239dbb8faccd869f7f4fa7aec6db66e60954eebd142684ba7195fc68a81cb. All formal acceptance statuses remain not_run. Raw evidence in ../benchmarks/evidence/interaction-development-855d4fa-{python,rust}.json. Original Python SHA256 744a5ac368901a3d395597e73884f6b2af5c21368c8303298b6394920516e2bf; Rust ee19422aaf5836ebb05cebc20ede207bb3bfdd70f6ef6b261573b8cb94b491d0.

## R18 changes

- ea92142a64f18a555eec05a512d30ae6d75aecdc: bounded physical edit keys and undo. Exact owned Edit HWND, independent approval, durable dispatch barrier, focus and idle guards. No arbitrary hotkeys or replay in plans/recipes.
- e7da21a81427e43d5c522d1c99d8ffd02b6b096f: paired actual native workload harness; alternating backend order, separate fresh workers, warmup, independently verified effects, process-tree RSS/CPU and loop lag. Existing Rust wheel only, not a new kernel.
- fdac8f753e026f661c1aa21afcfb2fa90d4b1191: retain failed fixture diagnostics, no blind replay.
- 73adba512b28c84d630649d0419cfb8fbb93b4f0: bounded physical_click on exact owned native button, stable distinct effect locator, visible foreground, medium integrity, 96 DPI, native hit-test, cursor recheck, one durable approved batch. No coordinate API or arbitrary mouse/drag. OS input races cannot be eliminated. Dedicated opt-in foreground fixture for click and edit actions added/updated; positive real foreground checks not run.

Final targeted verification job cf36991d1ad34339ac05573dd7b53997: 51 passed, 5 skipped for each strict backend; Ruff passed, Mypy 513 files passed. Earlier mypy failure in mock fixed. Five skips are intentional real foreground tests. One previous test invocation had uncertain operation state; not acknowledged or replayed as a mutation. Separate read-only test job supplied evidence.

## Benchmark and CI limitations

Browser initial real paired smoke passed, one measured pair after warmup, insufficient to qualify performance. Desktop initial worker failed exit 1 without original traceback; separate independently seeded Python diagnostic succeeded twice, but initial failure not root-caused. Diagnostics preservation implemented. Thirty paired runs required, no speedup or Rust-kernel qualification asserted.

R17 docs-only eafc38e regular CI run 48426160142 all four jobs succeeded. Native CI run 48426160176: Windows and ARM64 succeeded, Linux AMD64 had 1 failure, 3512 passes, 264 skips in tests/test_perf_benchmark.py::test_exec_cost_real_sdk_paths_are_equivalent_and_isolated. Root cause unresolved. Fresh CI necessary on current revision.

## Still open

50/60 distinct development scenarios covered by exact historical reports (Browser 20/20, Desktop 12/20, CrossApp 9/10, Security 9/10). Missing: desktop-switch, desktop-keyboard, desktop-hotkey, desktop-mouse, desktop-drag, desktop-explorer, desktop-telegram-settings, desktop-telegram-draft, cross_app-chatgpt, security-focus-steal. Bounded input implementation and opt-in tests do not constitute passing these scenarios. Dedicated authorized foreground host, real app test accounts, actual focus-steal/drag/DPI cases, full formal 180 trials, qualified real paired performance, 1/24/72 hour continuous soak, independent review and release gate remain open. No version bump, production restart, main merge or release authorization inferred.
