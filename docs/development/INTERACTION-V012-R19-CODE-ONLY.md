# R19 code-only checkpoint

Base commit: 494a53eeffd9348cc829fb32e5620989a017fb77
Branch: feat/unified-interaction-v012

The operator requested implementation first and deferred all test execution until the end of coding. This checkpoint is an unvalidated local working tree, not a release candidate. No build, pytest, Cargo check/test, lint, new benchmark, model run, external app session, or new CI dispatch was performed in this phase. Previous paired benchmark job 124df443c4f147ca83df9ebae000dbcd was cancelled; partial evidence is not qualification. No push was made.

## Source additions
- Experimental Rust exact locator and delta reuse kernels, bounded packet codec, strict explicit candidate API. Python production matching/delta unchanged. Candidate parity tests and separate paired microbenchmark source added.
- Physical switch: source and destination ownership, ordered surface locking, foreground and exact identity checks, independent approval and recovery, uncertainty fencing.
- Physical drag: bounded same-root native button endpoints, unique structural locator, hit-test and geometry checks, isolated worker dispatch, independent effect verification and recovery. Windows fixture and deferred tests included.
- Trusted host physical preview registration and separately reviewed action endpoint, disabled by default.
- Reviewed application profiles and host-controlled goal submission, durable profile-bound task identity and task-ID lookup, context guards around reading and dispatch. Explorer policy is read-only. Telegram policy permits only reviewed settings navigation and local draft changes, never message submission. No real app locator/account assumptions are embedded.
- Continuous soak harness for 1/24/72 hours using one live engine, isolated state, native browser and owned WinForms fixture, independent effects, heartbeat evidence, and no completion credit for interruption. Max 200 cycles / 800 verified actions to respect existing live receipt capacity. No artificial clock or ledger resets.

## Open implementation and integration boundaries
Real Explorer shell-window acquisition and attach-only reviewed task support still require implementation and review; owned desktop profile identity is intentionally not relaxed. Telegram settings/draft and ChatGPT connector need dedicated accounts, reviewed live locators and independent host integration. The app-profile contract alone does not provide these integrations. Physical input is a bounded opt-in pilot; arbitrary gestures/hotkeys and all DPI/layout combinations are not claimed. Source for positive foreground/drag/switch tests is present but unexecuted. Additional native geometry/image/tree kernels are not activated: the Rust plan requires measurement to justify each. The new Rust module itself remains unbuilt. Formal acceptance manifest remains unchanged; prior 50/60 distinct development evidence belongs to historical code, not this tree.

## Final validation queue (not started)
1. Review complete diff and resolve remaining real-app/host implementation boundaries.
2. Freeze the full candidate and run syntax, lint, type and build checks; build a candidate wheel separately from the previously validated wheel.
3. Run focused unit, differential and native integration tests in strict Python and Rust modes.
4. Dedicated foreground and external-app checks, real model/connector scenarios, full formal manifest with independent repeats, strict safety/security review.
5. Qualification of each Rust candidate with conversion/FFI cost, paired real workload performance and existing primitive regression gates; keep Python default for unqualified candidates.
6. Actual uninterrupted 1/24/72-hour soaks and clean-source full CI. Resolve historical Linux AMD64 CI failure and Desktop benchmark issue without weakening assertions.
7. Only then make validated commits, push for CI, and seek separate review/authorization before release.

No acceptance, performance improvement, passing test result or release readiness is asserted for the new source.
