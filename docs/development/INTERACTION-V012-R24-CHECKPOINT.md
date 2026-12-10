# R24 worker deadline and hosted qualification repair

Base: 4cbfb9c4b4a2e4dc4da1481e00f0e96d08f6684d. No release approval.

## Completed evidence on the base commit
- Independent development trials: Python 150/150, Rust 149/150, zero skips, source stable. One desktop-set-2 Rust-mode trial ended uncertain after a durable may_dispatch checkpoint, without a recorded result (runtime_ended_without_known_result). No replay or reclassification of the failed action. Root cause of the native provider's lost result is not established; new pure Rust candidates were not active.
- All four standard CI jobs and Native Backend Acceptance across three architectures succeeded; packaging and installation validation passed. Dedicated qualification run 48449601072 failed all four jobs before any foreground or soak workload because the temporary Python script could not import tools.
- 30 paired real Browser and Desktop measurements passed, and 30 paired live context candidate measurements passed. Browser cold P95 1069.54/1031.87 ms Python/Rust; warm 601.06/596.58 ms. Desktop cold 7481.98/7512.12 ms; warm 6671.71/6769.47 ms. Experimental context full task P95 605.24/607.46 ms (reference/candidate). No activation gate met by these whole-task measurements. Evidence job 279ecbad982945cbbed920bd0cacf0a3.

## Changes
The parent worker watchdog now passes a private absolute monotonic cutoff to mutation workers, reserving 0.5 seconds for result publication/exit. Child action and resource admission budgets are bounded by that cutoff and the original approved timeout. Original action payload/digest unchanged. Deadline at the dispatch barrier remains conservative; a blocking COM call may still exceed the budget and become uncertain. This corrects a concrete budget mismatch, not a proven cure for the historical native-provider failure.
Hosted qualification imports from the exact checkout; the foreground suite includes three independent SetValue trials with JUnit, verified receipts and cleanup checks. All actual foreground/soak prerequisites remain intact.

## Local verification, no graphical fixtures
Ruff pass; Mypy 544 files; complexity zero regressions; 51 focused tests passed in forced Python mode, including deadline, worker watchdog, admission, engine, fault, physical-contract and UIA-cache tests. Embedded workflow Python syntax checked. Actual desktop regression and one-hour qualification remain pending hosted execution. No new local GUI test started, no live service restart, no merge or release.
