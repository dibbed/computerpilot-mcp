# Changelog


All notable project-level changes are documented here.

Project releases do not bundle upstream tunnel-client/Cloudflared executables; managed runtime provenance and verification rules are documented in BINARY_PROVENANCE.md.

## [Unreleased]

## [0.12.1] - 2026-12-15

- Add the experimental read-only `test_audio_delivery` native MCP tool to the full catalog, returning one integrity-checked synthetic WAV AudioContent block. No arbitrary file paths, external upload or changes to binary text reading.
- Include the fixed fixture in wheel and MCPB distributions, test profile restrictions and retain existing Rust and Tunnel behavior. Client-side audio understanding is not established; `read_media` is not included.

## [0.12.0] - 2026-12-13

Published on GitHub and PyPI as a Cross-Platform Preview; the following December 12–13 entries record historical qualification work.

### 2026-12-13

- Resolve browser locator uniqueness and ancestry in one bounded read that preserves cancellation on Python 3.11. Check native visibility and enabled state together after proving target identity, before the final password check.
- Record the owner's explicit v0.12.0 policy amendment: independent human sign-off is optional; all nine exact-source machine workflows, authenticated raw evidence and current attempts, owner-only publication and main-push checks remain required. Do not represent an absent review as approval.

### 2026-12-12

The repair branch uses v0.12.0 package metadata for validation. Publication and live upgrades remain pending.

- Require formal trials to record their own backend and clean fixture state. Check the exact pytest case, observed events, expected fixture file digests, cleanup and source fingerprints before counting a pass.
- Verify downloaded GitHub artifact digests, match local qualification inputs to those archives, and recheck raw soak events, native parity and installed packages.
- Record Windows process creation and a separate 4 KiB pipe round trip after the desktop benchmark. These diagnostics leave the paired workloads and thresholds unchanged.
- Rehearse a disposable v0.11.0 backup, offline migration and restore on Windows and Linux. Retain the three source packages and checksums for inspection.
- Preserve native wheel archive paths when retaining ARM64 readiness evidence. Require all three acceptance jobs and distinguish the skipped, dispatch-only diagnostic.
- Retain CI JUnit reports and add a read-only hosted workflow to recompute the release gates from specified run IDs.
- Require explicit owner publication of v0.12.0 from the exact qualified main SHA, with authenticated aggregate evidence, unchanged workflow attempts and current independent approval; a release commit subject alone is insufficient.
- Recheck semantic UIA deadlines under the recovery journal lock before recording may-dispatch. Preserve uncertainty after that barrier, distinguish deadline failures from generic runtime errors, and retain bounded benchmark clock/budget and failed-trial diagnostics.
- Open verified scratch copies during offline migration so SQLite cannot create WAL or shared-memory files beside rollback sources. Recheck the originals before publishing the preview.

## [0.12.0-rc.1] - 2026-12-11

Release candidate only. Stable v0.11.0 remains the default distribution. Interaction is opt-in; external qualification and independent human review remain open.

- Support guarded SemVer release candidates with canonical PEP 440 package versions; exclude prereleases from registry advertisement.
- Add explicit installed CLI and MCPB interaction-preview opt-in and clean-install catalog verification.

### Fixed
- Preserve missing-executable errors on POSIX without an unowned retry.
- Canonicalize isolated pytest paths before subprocess imports, including Windows short-path aliases.
- Clarify product scope, first-use workflow, competitor trade-offs and platform/security limitations.
- Share monotonic execution deadline observation between durable workers and bounded commands, including spawn/bookkeeping time and late completion. Move the durable dispatch gate after ownership preflight.
- Recheck cancellation and deadlines after resource admission; release late capacity permits before dispatch. Preserve redacted blocker diagnostics and avoid quarantining claims when no operation was dispatched.
- Prevent newer competing scoped jobs from repeatedly bypassing the oldest known resource-blocked scoped job while independent jobs progress. Exclude host-exclusive and inherited-capability waiters from the new priority fence.
- Preserve newer dispatch evidence with version-conditional reconciliation; do not infer death from inaccessible process identities or report orphan cancellation success after incomplete termination.
- 2026-12-10: Harden v0.12.0 interaction pre-dispatch safety across CLI task lifecycle (`task_request_id` review binding, secret `expected.equals` redaction, reverse partial-open cleanup, read-only `status`), `ActionReceipt` `model_validate`/`model_copy` invariants, `OperationRecoveryJournal.interaction_pre_dispatch_proven` DAG retry gating, end-to-end bounded repair wiring (`run_plan`, `run_admitted_plan`, `run_plan_task`, `run_goal`, `run_program`, CLI/MCP/ReviewedHost), `LocalIconTemplateMatcher` budget bounds, `BrowserInteractionDriver._revalidate` Playwright stale-navigation pre-dispatch classification, and `scripts/interaction_formal_acceptance.py` `SCHEMA_VERSION=2` with `MCP_NATIVE_BACKEND` propagation.

### Added
- 2026-12-10: Add durable CLI task parity (`core/interaction/cli.py`), 8-state receipt ledger mapping and settled-only bounded eviction for `ActionGate` / `OperationRecoveryJournal`, `LocalIconTemplateMatcher` non-text PNG icon localization (`core/interaction/vision.py`), bounded pre-dispatch `run_plan_with_repair` (`max_repairs <= 2`, `core/interaction/plan.py`), and `scripts/interaction_formal_acceptance.py` 60-case / 180-trial reconciliation reporting.
- 2026-12-10: Record Interaction v0.12.0 per-kernel ADRs (`P00/N00`, `P02-P04`, `P05`, `P06-P07`), Win32 FFI/browser handle diagnostic, security review package, and pre-release `v0.12.0` draft notes (keeping `pyproject.toml` and `core/config.py` at `0.11.0` pending blocked external gates and explicit release PR approval).
- 2026-12-11: Record R29 checkpoint, updated traceability matrix, `INTERACTION-V012-R29-HANDLE-AND-NATIVE-ADR.md` (covering all 6 candidate symbols, 30-rep Chromium batch/query/delta attribution, cold subprocess probes, and R28 handle slope clarification), expanded vision corpus tests, and archived `2026-12-10-r29-*` benchmark/formal evidence.
- Add an optional fail-closed Windows Sandbox guest-launch profile without changing the default full host profile.
- Share adaptive launch pressure decisions in the job reservation transaction; expose effective cap freshness in resource health.
- Atomically gate fresh native-job resource activation by active/quarantined job capacity, including bounded stale-owner recovery.
- Enforce a measured Ruff C901 complexity regression budget in CI; retain existing debt as a named baseline.
- Isolate short job/workflow status and cancellation calls from default SDK workers and long job waits.
- Settle only verified dead descendant dispatch records after owned tree cancellation; preserve unmatched and unknown roots.
- Preserve structured pre-dispatch deadline outcomes for project test runners; verify soak MCP restarts against the same retained workflow database.
- Record empirical per-job p95 latency, dispatch observation coverage and sampled host available memory in independent job benchmarks.
- Add workflow schema v13's durable per-dispatch root ledger, with pre-spawn intents and individual settlement; preserve legacy ambiguous evidence and prevent release while any managed attempt remains unsettled.
- Fence DAG completion, lease-loss recovery and manual reconciliation against unresolved dispatch roots; surface schema incompatibility and dispatch counts in runtime health.
- Isolate pytest default state, memory and tunnel directories before module imports and propagate isolated state to application subprocesses; retain the production defaults.
- Keep the default full profile deliberately unsandboxed within the running OS account; verify explicit cross-directory effects in the real MCP API.
- Atomically reserve dependency-ready DAG step capacity, resource claims and their attempt binding in one SQLite transaction. Reject stale lease decisions after writer-lock acquisition.
- Consider live pending external resource requests before durable worker launch, and fence stale launch recovery against concurrent worker identity updates.
- Separate terminal/background-start worker admission from the default SDK thread budget; settle dead child analyzer permits after native cleanup of active parent claims.
- Require an isolated concurrency/recovery soak in CI and benchmark actual independent durable commands with observed dispatch concurrency and output evidence.
- Coordinate public background commands with the same resource declarations as foreground commands, retaining claims through owned process settlement and cancelling pending admission on shutdown.
- Add explicit trusted repository-scoped Git mutation admission; keep unknown hook/filter effects host-exclusive by default and protect linked-worktree metadata.
- Add a restricted observer tool profile with native dispatch allowlisting and external extension denial.
- Add optional advisory host-pressure job launch capacity and a panel execution-phase projection without changing persisted job status.
- Extend the existing isolated workflow soak harness with independent jobs, bounded waits and resource leak checks; refuse nonempty roots.

### Tests
- Add controlled-clock, real-process, contention and fault-injection regression cases to existing test files. Keep end-to-end tracing focused on actual timeout/termination rather than subsecond admission timing.

## [0.11.0]

### Compatibility and distribution
- Require Python 3.11+ across runtime, launchers, lockfile, CI, MCPB and native release wheels; remove the vulnerable Python 3.10 Pillow pin.
- Add isolated PyPI wheel/sdist, explicit state directory, observer-default stdio entrypoint and OIDC Trusted Publishing.
- Add optional local bearer authorization, reproducible benchmark and soak evidence, and opt-in experimental unified transactional authority (split remains default).

### Fixed
- Persist authenticated panel Stop intent before acknowledging shutdown; suppress same-boot automatic launcher retries and logon recovery until a validated explicit manual start. Preserve crash retry, panel Restart, console shutdown and new-boot recovery.
- Scope direct terminal admission to the working directory or explicit cooperative resource declarations by default, while retaining explicit host-exclusive and legacy read-hint behavior. Protect the working directory itself with an exact read claim when resources are declared.
- Keep jobs blocked by active, currently leased workflow resource requests queued so independent jobs can use available workers. Expired or unverifiable holders remain subject to authoritative admission and recovery.
- Prevent inherited native capabilities from replacing ancestor dispatch identities. Preserve conservative dispatch-unknown evidence when overlapping process roots cannot be represented by a single recovery marker.

### Changed
- Standard launchers inherit a consistent higher concurrency profile: eight durable jobs and four shared analyzers by default, while preserving explicit overrides and conservative direct-Python fallbacks. Existing DAG caps, resource locks and recovery safeguards remain intact.

### Tests
- Extend existing tests with real mixed durable-job/terminal/file concurrency, independent cancellation and claim reuse, workflow lease admission and expiry, background sibling isolation, overlapping/inherited dispatch recovery, launcher budget inheritance and real eight-job overlap. Add panel Stop authentication, write-failure, legacy retry, manual resume, boot-wait race and launcher-origin regression coverage.

See [v0.11.0 release notes](docs/V0.11.0-RELEASE-NOTES.md).

## [0.10.1]

### Fixed
- Enforce durable job queue deadlines during resource admission and at the final pre-dispatch boundary; an expired job cannot start its command.
- Keep jobs blocked by observable live native resource holders queued instead of reserving every worker slot. Independent jobs can run while those resources remain occupied; authoritative resource admission and ownership safeguards remain in place.
- Add regression coverage for external resource contention, queue expiry and independent worker progress.

See [v0.10.1 release notes](docs/V0.10.1-RELEASE-NOTES.md).

## [0.10.0]

### Added and changed
- Add opt-in Windows logon recovery, background supervision, adapter/DNS startup hints and a workspace-wide launcher lock.
- Default public durable jobs to workspace-scoped `auto` admission; independent workspaces can overlap, while conflicting resources and explicitly exclusive host-wide work remain coordinated. Preserve legacy job identity and deduplication.
- Limit sustained polling recovery with a Supervisor-owned circuit breaker and fresh-poll stability checks; avoid restarting an actively retrying network poller or an upstream-rejected connection. Record recovery budget and shutdown source.
- Integrate verified managed native wheels, exact-source packaging, native-owner recovery hardening and bounded project/search/browser/document optimizations.

See [v0.10.0 release notes](docs/V0.10.0-RELEASE-NOTES.md) for compatibility and validation scope. The dated entries below preserve earlier implementation milestones; the final public job default is `auto` as described above.

### Platform support
- 2026-11-30: Limit official CI, native acceptance and future release packaging to Windows amd64 and Linux amd64/arm64. Retain macOS adapters and legacy wheel validation as unsupported experimental source compatibility. Published release history is unchanged.

### Fixed
- 2026-11-16: Harden cross-language class/ID evidence against false JS regex references, dynamic classList arguments, HTML template bindings and JSX spreads. Add source-located executable inline HTML script evidence, Windows junction exclusion, bounded JS call scanning and linear CSS rule scanning. Verify pathological inputs and real multi-language provider behavior with adversarial regressions.
- 2026-11-16: Add bounded static cross-language class/ID references for HTML/CSS/JavaScript/TypeScript and JSX/TSX, with explicit incompleteness for dynamic selectors. Enable reviewed pinned HTML/CSS LSP providers (including CSS-family suffix routing), recover real Push Diagnostics from servers that reject their advertised pull method, and increase the LSP memory ceiling to 768 MiB per session and 3 GiB aggregate while retaining cleanup and resource protections.
- 2026-11-16: Prevent Pyright from exhausting the persistent 512 MiB LSP limit on this repository by explicitly scoping first-party Python sources and excluding generated test/output workspaces. Verify live root diagnostics and document symbols, add a regression guard for tracked source coverage, and document five-language LSP expansion constraints.
- 2026-11-16: Add resource-aware parallel durable jobs with batch submission, independent cancellation and stdout/stderr cursors, queue fairness and explicit resource declarations. Complete the full 2,613-outcome test suite (2,578 passed, 35 skipped) on a clean Git worktree; keep undeclared commands exclusive by default.
- 2026-11-15: Keep Supervisor retries independent of console output and show per-generation local startup results. Add safe blocker details for resource waits, tool catalog fingerprints, and a read-only Windows scheduled-task status tool. Verify durable job reconnects and incremental Codebase Memory watch behavior with disposable fixtures.
- 2026-11-15: Accept long provider tool descriptions within the catalog byte budget while keeping public previews bounded. Support explicit dependency directories in the extension-only PATH, show recent external call errors and managed resource wait counts, and allow foreground command outcomes to be checked by operation ID. Keep private command IDs out of recovery records and enforce the command deadline even when a child leaves its input pipe full.
- 2026-11-13: Repair incomplete wheel installs in the project virtual environment during startup, quarantine interrupted pip uninstall files, and stop launcher retries when dependency setup fails.
- 2026-11-09: Reap identity-matched Windows descendants that a broker launcher placed outside Job Object authority, verify Job Object termination and quiescence before reporting cleanup, keep cleanup independent of MCP runtime imports so a bootstrap interpreter that installed pywin32 after startup can still settle escaped processes, enumerate Windows parent/child pairs through a bounded Toolhelp snapshot so the first cleanup after spawn does not pay psutil's multi-second cold table walk, isolate tests from ambient live resource capabilities, and add explicit guarded settlement for opaque child capacity after quarantine.
- 2026-11-08: Let the pip `pyright-langserver` launcher find the discovered Node runtime while keeping the rest of the parent environment filtered, restoring the default one-shot LSP path on Linux and Windows.
- 2026-11-08: Stop owned browser sessions, pools and the Playwright driver when the last MCP server lifetime ends; fence new browser operations during cleanup and retry incomplete cleanup before reuse.

### Documentation
- 2026-11-08: Document verified Linux and Windows cross-platform acceptance, macOS CI scope, the shared security model, and the current versus published release status.
- 2026-10-29: Record guarded v0.9.0 publication on `21b659939430edf93af4a8d71b38190766cf3971`, all ten PR/main gates, verified downloaded archives and current release authority. Preserve both immutable release tags; this evidence update does not change release assets or runtime behavior.

## [0.9.0] - 2026-10-29

### Release
- Collect changes since 0.8.0: durable background verification, bounded parallel workflows and resource claims, persistent multilingual language intelligence, opt-in package-runner verification, compact typed outputs and native file batching. See [release notes](docs/V0.9.0-RELEASE-NOTES.md) for compatibility, upgrade/rollback and measured limits, and [validation](docs/V0.9.0-VALIDATION.md) for release-specific evidence.
- Synchronize current documentation and add regressions for Unicode/window Batch equivalence and cleanup, five-target pinned-ref packaging, private untracked state exclusion and mismatched runtime/package versions.

The dated entries below preserve implementation-time milestones and gates; the release notes describe the final shipped scope and acceptance.

### Changed
- 2026-10-28: Record actual GPT/Tunnel file-only Batch acceptance: 1,470 successful calls, complete equivalent results and 83.37% lower N16 p95 against direct parallel reads. Document persistent operator activation, unchanged resource budgets and retained load/measurement limits.
- 2026-10-28: Reuse immutable Windows file API declarations across contained reads while retaining per-read handles, ancestor/reparse checks, source identity checks and durable claims. Add a Windows handle-lifetime regression covering ancestor/file rename denial and cleanup.
- 2026-10-27: Add default-off native file batching alongside the full tool catalog, live descriptor eligibility lookup and bounded phase timing. Extend the isolated production benchmark with client-parallel baselines, paired tail overhead, owned stdio/loopback HTTP transports and explicitly simulated per-call delay. Live activation remains gated on local and actual plugin acceptance.
- 2026-10-27: Reuse one serialized SQLite connection for native read-batch resource claims, retaining FULL durability and rollback isolation. Retire the connection after actual batch draining, fence restarted reader generations, and check standalone benchmark connection cleanup. Normal WorkflowStore callers keep per-operation connections.
- 2026-10-26: Add an isolated production native-read-batch benchmark alongside the existing prototype, measuring real MCP calls, response equivalence and drained batch counters.
- 2026-10-26: Implement an unreleased, explicitly selected seven-tool `read_batch` profile and typed, bounded `native_read_batch` for independent local text windows. Reuse the native reader and durable resource claims; cap local paths, source/response bytes, concurrent reads and cancellation without changing legacy catalogs or activating the current operator server. Include actual MCP request-count and cancellation tests.
- 2026-10-26: Recommend existing safe_refactor/apply_patch tools for known independent edits and submit_job/job_wait for durable commands, while retaining direct execution for short commands. Add advisory intents without merging requests or changing edit/recovery behavior.
- 2026-10-26: Guide native file/search/Git operations and direct executable selection; add an advisory PowerShell intent for cmdlets/pipelines with capability denial and existing cost/latency tiers. Keep execution permissions and public schemas unchanged.
- 2026-10-26: Correlate native audit/timing records, recovery-operation references and durable job workers with bounded private trace metadata. Preserve command idempotency and public tool payloads, propagate context through DAG workers, and retain the worker's single SQLite connection.
- 2026-10-26: Fail fast on quarantined native resource conflicts, load local Windows runtime settings at startup, exclude isolated LSP fixtures from project/test discovery, and isolate semantic-edit test state from unrelated resource fences.
- 2026-10-26: Add an opt-in `exec_cost` benchmark suite for equivalent native/process/PowerShell reads and searches, sequential/batched edits, and direct/durable commands. Use randomized paired samples, output hashes, isolated source/state and verified worker cleanup; retain failed fixtures and report unavailable worker timing explicitly.
- 2026-10-26: Support bounded push diagnostics in opt-in persistent TypeScript and PHP sessions, synchronize publications with admitted documents, and keep TypeScript navigation on the semantic server. Add explicitly pinned Intelephense for native Windows PHP with private session storage and isolated licence lookup. Strengthen real-provider acceptance to verify cross-file definitions, references, clean/error/repaired diagnostics, edits, restart and owned cleanup; provider activation remains operator controlled.
- 2026-10-26: Compact generated native output schemas while preserving runtime validation, wire payloads, local references, nullable constraints and conditional non-null guards; keep native inputs and discovery metadata unchanged and shared schemas identical across profiles. Add actual wire output-schema byte totals to the existing catalog benchmark. Normalize smaller-profile byte/token allowances to the original full-profile 20% absolute increment because shared definitions have a fixed cost; encoding counts do not establish client prompt cost, billed usage or live-model quality.
- 2026-10-25: Align advertised diagnostics schemas with full/unchanged report requirements, including related documents, and require a nonempty reason for skipped verification stages. Preserve the existing runtime checks and wire payloads.
- 2026-10-25: Publish and validate typed output contracts for ten context, search, status, verification, diagnostics and routing tools while preserving their wire envelopes, uncertainty and advisory boundaries. Redact opaque language diagnostic data before publication and reject unsupported persisted status versions without exposing their values.
- 2026-10-24: Initialize the health probe server with disposable state and memory before importing the runtime, preserving real native smoke checks without opening operator job/workflow stores or running their queued work.
- 2026-10-24: Bound Startup Doctor checks with native process-tree ownership, capped output and flushed progress. Give the MCP health smoke request and total deadlines with safe phase diagnostics, and bound bootstrap cache/full-Doctor watchdogs so inherited pipes or stalled startup cannot wait indefinitely.
- 2026-10-24: Unify opt-in multilingual verification across direct `verify_changes`, durable `start_verification` and workflow actions. Omitted or previously stored requests keep the Python backend; `test_backend="auto"` adds only validated package runners under the existing claims, shared analyzer capacity and deadlines. Runner pins stay separate from the repository snapshot, stale inputs are rejected before dispatch, and a possibly executed test run with an unknown outcome is never retried or reported as passed.
- 2026-10-24: Add internal direct test-runner execution with pinned runtime/workspace/entrypoint identity, fixed versioned argv, bounded private reports, secret-safe results and owned process-tree cleanup. Preserve Python virtual-environment invocation and native verification defaults; multilingual verification integration remains separate.
- 2026-10-23: Add opt-in multilingual affected-test plans with bounded package evidence, explicit foreign-language coverage gaps in both backends, conservative package/root-suite fallbacks, rename/deletion provenance and global result limits. Selection never starts LSP or executes project code; Python verification defaults remain unchanged.
- 2026-10-23: Add read-only multi-language test-runner discovery with bounded manifest/config reads, nearest package roots, explicit runner ambiguity and installed-runtime evidence. Package scripts and JavaScript/XML configuration are never executed; only selected runner configs are read and hashed during discovery.
- 2026-10-22: Integrate opt-in multilingual semantic context into `code_context` through additive `language_id`, `backend`, and `semantic_anchor` inputs. The existing session owner now shares a 32-entry/16 MiB/30 s LRU cache with single-flight builds, fenced by full-source fingerprints, invalidation epochs, provider selection, worktree identity, and session/document generations; relations are filtered and paged only after one bounded snapshot. Omitted `language_id` preserves Python AST behavior, unavailable providers report honest incomplete results without spawning, and legacy request shapes remain compatible.
- 2026-10-22: Add an internal bounded semantic-context adapter with provider-qualified identities, capability-gated hierarchy queries, immutable owner-captured session/document evidence, strict hierarchy range checks, and snapshot-change rejection. Existing language-tool schemas and raw request results remain compatible; this adapter remains the sole semantic-context implementation.
- 2026-10-21: Add versioned internal project-evidence models and bounded manifest inventory with caller-root containment, duplicate-key denial, Python 3.10 TOML marker fallback and consumption-time hash checks. Reject raced directory evidence without exposing unverified names; existing AST APIs and tool catalogs stay unchanged.
- 2026-10-21: Add an opt-in 43-tool `coding_core` catalog with public-SDK registration filtering, pre-dispatch hidden-tool denial and explicit extension eligibility; preserve full/coding descriptors and require restart for profile changes. Static SDK journeys pass; the separately authorized live-model UX pilot remains pending.
- 2026-10-21: Serialize backup pin publication with retention, bind recovery reuse explicitly to the owning mutation when offloading language work, reject boolean LSP positions, isolate crash-test backup storage, and document typed/legacy compatibility plus fail-closed rename snapshot limits. Sample one-shot benchmark children during requests to avoid missing short-lived processes.
- 2026-10-21: Persist bounded workspace-edit evidence and exclusive verified backups before multi-file writes, roll back only byte-identical postimages, keep unknown outcomes uncertain without replay, and protect unresolved backups from retention; direct in-process edits now require the supervised recovery journal.
- 2026-10-21: Require LSP document versions and server snapshots for versioned workspace edits, reject duplicate or oversized edit plans before dispatch, and invalidate Python/context caches plus LSP sessions after successful writes.
- 2026-10-20: Add optional typed request models and suffix-derived language selection to the seven read-only LSP tools; legacy `params`, tool names, read-only annotations and response envelopes remain unchanged, and language/suffix mismatches fail before dispatch.
- 2026-10-20: Connect opt-in persistent LSP requests to server lifecycle and bounded health counters; keep blocking language work off the MCP loop and retain mutation admission until writes finish. Persistent mode remains disabled by default pending acceptance.
- 2026-10-20: Synchronize persistent LSP documents with negotiated versions, bounded UTF-8 disk snapshots and document retention; reject stale responses and retire sessions after provider or workspace identity changes. Persistent mode remains disabled pending lifecycle acceptance.
- 2026-10-20: Add an inert-by-default LSP session manager with bounded per-workspace queues, a single protocol owner, native process reuse, cancellation without replay, resource monitoring and quarantine on unresolved cleanup. Persistent mode remains disabled pending lifecycle integration and acceptance.
- 2026-10-19: Share bounded LSP framing and transport between clients, with a single protocol reader, fixed queue and request budgets, monotonic response correlation, bounded notification handling, and explicit denial of server-initiated edits. Persistent-session activation remains disabled.
- 2026-10-19: Defer runtime directories and durable job recovery to server lifespan; jobs and testing share one thread-safe lazy store. Catalog construction and advisory reads do not launch jobs; health reports unavailable before startup, and startup storage failures remain fail-closed.
- 2026-10-19: Validate standard LSP method parameters before dispatch, including strict UTF-16 positions, local workspace URIs and bounded JSON/documents. Malformed or nonstandard legacy parameters and unsupported partial-result tokens now fail with fixed safe errors; tool names and valid legacy requests remain supported.
- 2026-10-19: Bound Python context caches by content digests, entry/byte/build limits and stable source snapshots; retire generation metadata on eviction and invalidate containing projects for changed files. Preserve deterministic relationship pagination and explicit completeness. Add disabled-by-default pinned LSP provider configuration and native process-tree ownership with a minimal launch environment, pre-launch document guards, safe protocol errors and fail-closed cleanup. Persistent-session activation remains pending acceptance.

### Added
- 2026-10-18: Connect the shared MCP/worker DAG gate to documented `MCP_WORKFLOW_DAG_ENABLED` operator configuration, disabled by default. Planning and queued state remain available while disabled; sequential behavior and default cap 1 are preserved.
- 2026-10-17: Add schema-9 durable resource requests/claims and shared runtime-capacity admissions for feature-gated DAG execution, including canonical read/write exact/subtree conflict detection, cross-process fairness, lease-loss quarantine, managed patch/Git/terminal/job coordination, and one shared analyzer budget across foreground, background and workflow verification. Public DAG activation remains disabled pending graph-wide cancellation/restart recovery hardening.
- 2026-10-17: Add the feature-gated parallel workflow scheduler with bounded dependency-ready dispatch, one executor heartbeat, schema-8 active admission rows, fenced attempt tokens, durable dispatch phases, global/per-workflow step caps and late-result rejection; public DAG activation remains disabled pending shared resource and recovery gates.
- 2026-10-17: Add the gated workflow DAG foundation with explicit step identities/dependencies, deterministic graph validation, schema-7 dependency persistence and derived readiness while preserving legacy sequential execution bytes and keeping DAG execution disabled until scheduler/resource/recovery gates are complete.
- 2026-10-17: Add bounded opt-in concurrency to `collect_diagnostics`, preserving serial defaults, request-order stages and deterministic merged diagnostics while supporting an optional total deadline and partial sibling results on backend failures.
- 2026-10-17: Expose bounded `max_parallel_checks` (1–3, default 1) on foreground `verify_changes`, reusing the existing verification engine and preserving serial fix/fail-fast behavior unless callers explicitly opt into compatible read-only parallel checks.
- 2026-10-15: Add `start_verification` in profiles containing testing and jobs. Native verification reuses durable job admission, cancellation and output, reports bounded stage events and stale inputs, and supports opt-in parallel read-only checks without changing foreground defaults.

### Fixed
- 2026-10-27: Recheck native read-batch profile eligibility after read-slot and resource-claim waits, cancel timed-out checks, and reject dispatch when shutdown completes during the final eligibility handoff.
- 2026-10-26: Serialize workspace-edit backup publication and retention across cooperating processes; skip cleanup when the canonical recovery journal is unconfigured or malformed.
- 2026-10-26: Keep semantic context preparation capacity reserved after caller timeout or cancellation until the in-flight preparation completes.
- 2026-10-26: Keep native read-batch file opens anchored to the admitted root while directory links or junctions change; reject unsafe opens and retain existing read, cancellation and resource limits.
- 2026-10-25: Accept numeric full/incremental LSP synchronization capabilities used by Pyright while preserving denial for disabled or malformed synchronization. Allow the Windows launcher to load optional local runtime settings from ignored state storage.
- 2026-10-25: Bound terminal resource admission by the caller's timeout and deduct admission wait from process execution. Report quarantined ownership immediately without releasing its safety fence or leaving a pending command behind.
- 2026-10-25: Give package test runners a private temporary home so Node resolution works without inheriting operator home settings. Exclude Composer vendor packages from workspace discovery while retaining explicit installed-runner validation and background fingerprint guards.
- 2026-10-19: Reject unsupported future workflow schemas before changing journal mode or creating tables, under the existing migration lock. Preserve database bytes, rows and schema when an older runtime refuses a newer database.
- 2026-10-18: Confirm Windows analyzer-owner exit using an identity-checked signaled process handle, including delayed PID visibility. Finalize resource ownership before publishing job success; unresolved child capacity now fails the managed boundary while preserving its fence.
- 2026-10-18: Bind shared resource admission to a schema-11 runtime-budget fingerprint. Incompatible processes wait before dispatch, inherited capabilities cannot change budgets, and legacy active ownership remains quarantined after upgrade; SQLite triggers also reject old clients omitting the policy.
- 2026-10-18: Preserve terminal ownership after cleanup denial even through an inherited claim and failed quarantine storage. Reclaim positively dead resource-bound analyzer owners after normal job cleanup, retain live/unknown owners, and settle fenced retries that fail or cancel before dispatch.
- 2026-10-18: Confirm the owned Windows root process handle has exited before releasing a quiescent Job Object, and verify failed migration rollback with a fresh SQLite connection for Python 3.10 compatibility.
- 2026-10-18: Recompute a DAG's aggregate after explicit final resource resolution, preserve mixed branch outcomes across concurrent recovery, and keep exception payloads out of parallel workflow evidence and errors.
- 2026-10-18: Recover and reconcile every DAG branch without replay, preserve unresolved admissions, and recheck resume blockers atomically. Enforce action retry policy, share remaining intent/action/postcondition deadlines, bound file content checks, and serialize durable-job cancellation with a schema-4 pre-spawn barrier.
- 2026-10-18: Keep Git hooks and filters under exclusive durable coordination and native process ownership. Local Git reads, intent preparation, reconciliation, and test selection disable automatic fsmonitor, signature, external diff/textconv, maintenance, and implicit transport callbacks.
- 2026-10-18: Reject stale native resource capabilities using PID/create-time and live-process evidence, including zombies and inspection denial. Recovery quarantines active native owners whose identity cannot be verified, cancels their undispatched pending claims, and never unlocks possible effects. Isolate the safe-refactor crash fixture and own its full process tree so intentional crashes cannot block unrelated tests.
- 2026-10-18: Require native process-tree ownership for managed commands and durable jobs before execution; workflow children also require the current dispatch barrier. Release fresh claims on proven native-ownership denial before spawn. Block operator resource release while child capacity is unresolved, and permit identity-matched capacity reclamation only after confirmed owned-tree cleanup. Native owner tokens now retain PID/create-time identity.
- 2026-10-18: Confirm Windows Job Object quiescence through native accounting before releasing process ownership. Fail closed on inspection, termination, or handle-close denial, retain cleanup uncertainty on repeated calls, and remove PID-based fallback kills outside the native ownership authority.
- 2026-10-18: Settle DAG attempts as uncertain when their resource claim or analyzer ownership is unresolved, preserving results without projecting false success. Capacity admission reuses the same live lease/attempt validation inside its transaction, closing completion/cancel/replacement races.
- 2026-10-18: Add workflow schema 10 to bind analyzer capacity to its parent resource claim. Incomplete process cleanup quarantines capacity and parent ownership atomically; an active child permit also prevents parent release when quarantine storage fails. Upgrade preserves legacy unlinked permits and conservatively quarantines active claims; health reports unresolved ownership as degraded.
- 2026-10-18: Revalidate workflow resource capabilities against the live lease, attempt, execution admission, and cancellation state before nested dispatch. Bound admission history to 10,000 records per table by default, prune only released records, preserve unresolved fences on quota exhaustion, and cap claim keys at 64 KiB per request.
- 2026-10-18: Coordinate native filesystem mutations, atomic document publication, and transactional LSP workspace edits through the shared resource authority before acquiring local locks. Revalidate aliases after admission; command-backed refactors reserve exclusive host coordination.
- 2026-10-18: Preserve pending, active, and quarantined resource evidence and execution admissions during workflow retention, including concurrent changes after the eligibility scan. Quarantine standalone and inherited job claims on unresolved process or cleanup failures; a storage failure while recording quarantine leaves the active fence intact.
- 2026-10-17: Validate inherited resource ownership and scope before durable job dispatch, accept bounded encoded capabilities, and propagate them through owned child processes and analyzer threads so nested managed tools reuse the parent claim without self-deadlock. Caller environment overrides cannot replace the internal capability. Reject DAG Ruff fixes before persistence while preserving legacy sequential fixes.
- 2026-10-17: Keep standalone job resource state beside its jobs database and nested analyzer capacity in the validated parent authority. After confirmed owned-tree cancellation/timeout cleanup, release only analyzer permits matching captured PID/create-time identities, including Windows launcher descendants; incomplete cleanup preserves capacity and fails the job.
- 2026-10-16: Mark native UIA recovery records with an explicit pre-dispatch protocol so runtime crashes before `may_dispatch` resolve as known failed/not-dispatched work instead of false uncertainty. Preserve legacy records without the protocol marker as uncertain, and keep post-dispatch crashes fail-closed without replay.
- 2026-10-16: Reap recursively owned descendants during POSIX process-group cleanup so cancelling verification also terminates pytest in a separate session. Signal the owned process group before per-process reaping to avoid Darwin false cleanup failures after the last live group member exits. Continue cleanup after individual denials, report incomplete cleanup explicitly, and persist failed jobs even when secondary cleanup fails.
- 2026-10-16: Prevent background verification from reporting success without running full analyzers when syntax has no Python targets; bind explicitly requested excluded inputs to unambiguously framed snapshots and enforce snapshot deadlines during empty-directory traversal.
- 2026-10-16: Add an opt-in backup file-count quota alongside age and byte retention, expose its budget in health and panel configuration, and preserve protected restore points and conservative usage counts when a survivor cannot be restatted.
- 2026-10-16: Exclude generated worktree, Playwright CLI, and pytest temporary directories from recursive project discovery while preserving explicit-path inspection and raw inventories. Keep test selection conservative for existing changed Python files outside the scan, and clarify profile selection and canonical advisory intents without changing tool registration or routing policy.
- 2026-10-16: Keep supervisor child-enumeration fault injection on the runtime owner thread and observe state without consuming the simulated failure in process diagnostics.
- 2026-10-16: Isolate migration WAL tests' SQLite spies to their own database and exercise unrelated connections, preserving leak and startup-count checks across Python versions.
- 2026-10-16: Retry a failed lifecycle status publication on the existing managed-runtime watcher even before a control request, keeping active mutation counts observable after transient Windows sharing violations without idle status writes.
- 2026-10-15: Guard direct semantic UIA mutations, checkpoint private-safe numeric target identity before dispatch, and preserve uncertain outcomes after possible effects without replay. Keep legacy/file/external recovery compatible and omit locator contents from mutation audit records.
- 2026-10-15: Extract affected-test paths from the structured selector records before invoking pytest in change-aware verification.
- 2026-10-15: Require every `WorkflowExecutor` caller to pass an advisory route planner or explicitly declare `NATIVE_ONLY_ROUTING`; reject omission and `None` at construction. Native-only callers still reject routed steps before dispatch, and external MCP workflow actions remain unsupported.
- 2026-10-15: Synchronize the real-process lifecycle drain test with a release marker and cover a slow observer, preserving active-mutation assertions on loaded runners.
- 2026-10-15: Correct stale extension-authoring references to the implemented authenticated panel view, frozen budget evidence and existing local fake provider.
- 2026-10-15: Cancel the possible-dispatch recovery test only after its durable fixture effect marker, and cover delayed dispatch without weakening uncertainty or no-retry assertions.

## [0.8.0] - 2026-10-14

### Added
- 2026-10-13: Record finite per-owner 64-call outcome and latency windows, separating uncertain mutations from failures, and publish metadata-only external-call audit records through the existing bounded writer.
- 2026-10-13: Add a bounded in-memory extension owner/catalog health projection to the shared runtime collector, with generation, safe counts, UTC update/success/error times and monotonic state ages; disabled and policy-blocked definitions remain neutral.
- 2026-10-13: Add bounded schema-1 external recovery metadata (`external_metadata_version=1`), runtime-only random HMAC request correlation, and two-stage durable dispatch barriers (`prepared` -> `may_dispatch`) for external mutations without storing raw arguments or secrets.
- 2026-10-13: Activate guarded external mutation eligibility across direct calls, MCP wire, and advisory routing when trusted, explicitly classified and allowed, profile-eligible (`minimal` remains read-only for extensions), backed by a live catalog lease, `RUNTIME_LIFECYCLE` is `RUNNING`, and the recovery journal has unresolved capacity.
- 2026-10-13: Project exact operator-mapped external intents into advisory routing through shared live eligibility, with bounded safe rejection reasons and generation attribution.
- 2026-10-13: Add the external.mcp route value and bounded immutable operator-policy provenance while preserving native route serialization and the deterministic-v1 policy.
- 2026-10-12: Add the contributor execution contract, native/extension authoring and testing standards, and the local extensibility execution ledger.
- 2026-10-12: Add strict immutable extension definitions, exact namespaces, a bounded opt-in offline configuration reader and private minimal env-only credential references; provider activation remains gated.
- 2026-10-12: Add isolated local MCP fixtures for protocol, catalog, cancellation, lost-response and owned process-tree tests; keep extensions disabled in both CI matrices.
- 2026-10-12: Validate complete accepted provider schemas without network retrieval and return a Core-owned external result envelope through public SDK requests.
- 2026-10-12: Bound complete external result envelopes, return explicit overflow previews, and allow sanitized retained JSON artifacts only through an explicit operator tool policy.
- 2026-10-12: Add a public MCPServer list/call bridge for approved read-only external tools, preserving exact provider input schemas and native tool dispatch.
- 2026-10-12: Report separate native/external/total discovery counts and attribute only eligible live external recommendations across all nine existing profiles.
- 2026-10-12: Coalesce provider catalog refresh and public modern/legacy change notifications, preserving runtime schema fingerprints and monotonic catalog generations.

### Changed
- 2026-10-13: Bound resolved external operation history during journal compaction (`1,000` resolved operations / `30` days) while preserving native history and never evicting unresolved operations; enforce an unresolved external mutation quota of `128`.
- 2026-10-13: Keep external discovery execution metadata consistent with eligible router policy, aggregate external routing metrics without provider labels, and defer visual routing to v0.9.0.
- 2026-10-13: Use one live candidate snapshot for routing decisions and explanations, preserving deterministic-v1 ordering and identifying external scores as operator policy estimates.
- 2026-10-12: Keep the v0.8 master plan only in the operator's Windows Downloads directory; replace the repository snapshot with a brief contributor handoff and use short-lived milestone branches with pushed checkpoints and verified merges to main.

### Fixed
- 2026-10-13: Expose safe startup extension-configuration errors independently of the native Doctor cache, preserve disabled/empty zero-provider behavior, and identify stale runtime diagnostics in the panel Doctor summary.
- 2026-10-13: Keep runtime health totals coherent with one final extension generation; cap complete native/extension publication at 512 KiB, preserve truncation and suppress stale or prior-generation routability in the bounded Supervisor reader.
- 2026-10-13: Derive external tool annotations from operator mutation policy; stream bounded recovery admission and operation lookups, record policy fingerprints, and keep read-only calls responsive during deadline-limited mutation journal contention.
- 2026-10-13: Execute recovery acknowledgement, reconciliation, and external quota admission inside a full interprocess file-lock read-check-append transaction, and preserve `known_result='returned_error'` alongside `external_outcome='not_dispatched'` for pre-dispatch failures.
- 2026-10-13: Reject diagnostic all and unknown execution profiles at the shared extension guard, and retain legacy connection exposure limits in router recommendations.
- 2026-10-13: Validate real HTTP catalog changes by relisting after notifications until the requested state, tolerating earlier startup notifications within the same bounded deadline; separately prove SDK cache invalidation with a public positive-TTL fixture while preserving production TTL0.
- 2026-10-13: Honor positive finite startup/handshake/discovery/call deadlines and operator/Core ceilings in direct extension calls as well as public calls, including admission queue time.
- 2026-10-13: Interrupt live extension owners on STOP/RESTART, release startup slots after discovery, revalidate queued launches and reconnect lost transports under the finite budget without replaying calls; verify real stdio/modern HTTP entrypoints and native-only legacy stateless HTTP.
- 2026-10-12: Require operator launch approval and permitted trust before extension start/restart, direct connection and call admission, including revalidation after queue waits.
- 2026-10-12: Remove unvalidated extension environment overrides and sanitize credential echoes, provider exceptions, SDK payload logs and credential-bearing stderr before public output or diagnostics.
- 2026-10-12: Bound expanded schema-reference work, reject tuple-form schema bypasses, and cover numeric/escaped binary credential echoes and SDK dispatcher payload logs.
- 2026-10-12: Resolve local schema references by exact namespace and decoded JSON Pointer identity; reject nested targets that could enter unchecked metadata or evade complexity bounds.
- 2026-10-12: Recheck external profile, platform and credential authority after admission waits, withhold credential-bearing public schemas, and enforce one total queue/execution deadline.
- 2026-10-12: End startup timeouts before healthy keep-alive waits; bound discovery pages/cursors/aggregate bytes, public catalog envelope overhead, notification handles and state history.

## [0.7.1] - 2026-10-11

### Fixed
- Make Windows console shutdown graceful on the first Ctrl+C and promptly forceable on the second without re-entering the launcher restart loop or deadlocking the supervisor signal path.

## [0.7.0] - 2026-10-07

### Added
- Add the v0.7 Adaptive Execution Router with a shared execution metadata catalog, structured intent model, bounded `execution_candidates`, and read-only `execution_recommend` diagnostics.
- Add deterministic `deterministic-v1` route ranking across native filesystem/code/Git/process/system/document routes, semantic browser/UIA routes, and explicitly permitted raw desktop fallback.
- Add hard route safety constraints for profile/platform capability loss, destructive ambiguity, stale semantic refs, raw-desktop permission/destructive fallback, macro-preservation fidelity, and reserved visual routing.
- Add durable workflow execution-intent, selected-route, policy-version, decision, and bounded fallback-history persistence in workflow schema v6; routed workflow actions persist and validate their route before side effects.
- Add bounded routing metrics to `server_health` and an English-only Execution Routing section in the loopback Control Panel.

### Changed
- Enrich `recommend_tools` with execution metadata from the same shared catalog used by the router while retaining its existing keyword scoring/order.
- Route workflow execution through the actual registered MCP tool catalog and current platform capabilities; workflows without `execution_intent` retain their existing behavior.
- Keep uncertain workflow effects reconciliation-only: the router never blindly reroutes or replays an uncertain side effect.
- Increase the Windows full-profile catalog from 148 to 150 tools by adding the two read-only router diagnostics.

### Fixed
- Close OpenPyXL/VBA archive handles explicitly so macro-enabled workbook validation does not leak a ZipFile finalizer warning under full-suite execution.

## [0.6.0] - 2026-10-01

### Added
- Add a portable native-document domain with structured XLSX/XLSM inspection, bounded range/search/formula/table reads, and guarded workbook mutations without launching Excel.
- Add DOCX structure/metadata inspection, bounded paragraph/table reads and search, conservative run-aware text replacement, paragraph/table-cell mutation, and simple document creation without launching Word.
- Add PDF metadata/page inspection, bounded text extraction with artifact-backed delivery, and deterministic plain-text/Markdown PDF creation.
- Add document artifact descriptors, per-target process/inter-process write locks, staged validation, optional SHA-256 preconditions, backups, and durable file-hash recovery checkpoints before atomic publication.

### Changed
- Preserve XLSM VBA projects only when staged serialization keeps the VBA bytes identical; reject macro-bearing XLSX files instead of risking silent macro loss.
- Validate OOXML archive paths, duplicate members, encryption flags, CRC integrity, entry/expanded-size budgets, and excessive compression before document-library parsing.
- Keep DOCX formatting mutations fail-closed when a replacement crosses runs with different formatting, and document unsupported DOCM/comments/tracked-changes/header-footer/arbitrary-XML operations explicitly.
- Keep PDF extraction page/character bounded and reject encrypted text extraction; PDF creation intentionally supports a limited Markdown subset rather than arbitrary existing-PDF editing.
- Extend standalone operation recovery with durable pre-publication file-hash checkpoints so an interrupted document replacement can be reconciled without blind replay.

### Fixed
- Serialize concurrent mutations to the same document while allowing independent document targets to proceed concurrently.
- Checkpoint document file postconditions before atomic replacement so crash recovery can reconcile completed side effects without blind replay.
- Harden the supervisor watchdog recovery test against interpreter-startup timing variance under full-suite load without relaxing production watchdog behavior.

## [0.5.0] - 2026-10-01

### Added
- Add a structure-first semantic browser surface with bounded snapshots, targeted semantic queries, and generation-scoped node references that fail closed after navigation or mutation.
- Add semantic click, fill, select, structured waits, explicit tab management, bounded page extraction, controlled file upload, and sanitized byte-limited browser downloads.
- Expose semantic browser snapshot/action/stale-ref counters and accumulated download bytes through runtime health.

### Changed
- Keep selector-based browser actions for compatibility while allowing agents to prefer semantic role/name/label/test-id targeting before screenshots or coordinates.
- Add explicit semantic snapshot/extraction and browser-download resource budgets to runtime configuration.

## [0.4.0] - 2026-09-30

### Added
- Expand the loopback Control Panel into a ComputerPilot observability center with build/Git identity, managed tunnel metadata, resource budgets, host health, storage consumers, performance summaries, capabilities, workflow/recovery status, audit activity, memory metadata, and exportable redacted diagnostics.
- Publish a generation-scoped, redacted runtime-health snapshot from the live MCP process so the Supervisor can expose child-process resource, workflow, recovery, browser, capability, and tool-registration state without loading a second MCP server.
- Add split Control Panel APIs for lightweight summaries, events, paged jobs, incremental/downloadable job output, transport history, audit history, workflows, recovery, process inspection, configuration, System Doctor checks, diagnostics, and combined insights.
- Add guarded durable-job cancellation and runtime-owned process inspection to the local panel without exposing arbitrary process control or shell execution.
- Add token-protected Recent Jobs detail views with stored command, working directory, timeout/process metadata, exit/error state, bounded stdout/stderr previews, keyboard activation, and command copy.
- Upgrade Recent Operations into a searchable, filterable, paged diagnostics view with outcome chips, full-target inspection, safe metadata details, keyboard activation, and a dedicated detail dialog.
- Add generation-scoped, metadata-only MCP tool-activity snapshots so the Supervisor can distinguish an upstream command gap from a locally active tool.
- Add detailed Secure Tunnel transport classification for healthy polling, upstream idle, control-plane backoff, queue backpressure, dispatcher failure, response-delivery failure, MCP stalls, and confirmed poll stalls.
- Add bounded rotated `.agent_state/transport-health.jsonl` diagnostics plus Transport Health history in the Control Panel.
- Add a conservative poll-stall watchdog that only becomes restart-eligible after the runtime-reported poll deadline plus grace is exceeded for multiple consecutive observations.

### Changed
- Redesign the local Control Panel as a dense operations console with incident-first health hierarchy, sticky section navigation, explicit transport diagnosis, checklist-style Doctor output, workflow timelines, collapsible raw logs, and clearer status semantics.
- Make panel polling visibility-aware and single-flight guarded, with bounded fetch timeouts and explicit stale/unavailable feedback instead of overlapping background refreshes.
- Improve Control Panel accessibility and responsive behavior with semantic navigation, focus-visible states, modal focus trapping/restoration, scroll locking, reduced-motion handling, accessible filters, and mobile touch targets.
- Move synchronous runtime-health and snapshot-maintenance work off the MCP event loop where practical, reduce duplicate scans/stats, batch timing writes, and avoid unnecessary workflow/job database rereads.
- Keep the cross-platform core capability-gated: Windows retains native desktop/UI Automation and Job Objects, while Linux/macOS retain POSIX process-group ownership and portable filesystem, terminal, browser, Git, testing, jobs, recovery, and workflow support.
- Continue deterministic release packaging for five targets from one tracked source SHA: Windows amd64, Linux amd64/arm64, and macOS amd64/arm64.

### Fixed
- Stop treating `/readyz == 200` as sufficient evidence that control-plane polling is functional; detailed tunnel component health now participates in Supervisor recovery decisions.
- Never restart the local runtime merely because no new upstream command has arrived while control-plane polling remains healthy.
- Suppress expected loopback client-disconnect write failures such as Windows `WinError 10053` while preserving unrelated server failures.
- Harden Windows Job Object termination, durable job/process identity tracking, PID-reuse handling, orphan cleanup, and POSIX process-group ownership against partial process metadata and disappearing children.
- Keep backup, artifact, job, workflow, search-snapshot, benchmark, and health-state cleanup inside unlinked state paths and avoid following linked/reparse-point ancestors.
- Harden workflow migrations, queue ordering, crash checkpoints, reconciliation, postcondition validation, operation pagination, and retention against concurrent or stale state.
- Reject truncated search-snapshot continuations and recover staged benchmark cleanup safely after interrupted writes.
- Preserve configured timing output during rotation and avoid duplicate resource-health filesystem work.

### Documentation
- Rebuild the repository landing page around verifiable capabilities, platform boundaries, practical workflows, and a shorter first-run path.
- Add public guides for installation, architecture, platform support, tooling, configuration, troubleshooting, and the guarded release process.
- Update contribution, security, third-party, issue, and pull-request guidance for the cross-platform ComputerPilot MCP release model and non-vendored managed tunnel distribution.
- Add versioned v0.4.0 release notes and validation evidence while preserving older release records as immutable historical documents.

### Compatibility
- Keep the protocol-level MCP server identifier `ali_windows_agent_mcp` unchanged so existing client and Secure Tunnel configurations continue to work.
- Keep native desktop screenshot/input and semantic UI Automation Windows-only; Linux and macOS remain preview for the portable core.
- Keep Linux arm64 and macOS amd64 as deterministic package/updater targets without claiming a dedicated native hosted-runner validation lane.

## [0.3.0] - 2026-09-25

### Changed
- Rebrand the project from `windows-agent-mcp` / Local Developer Agent MCP to **ComputerPilot MCP** and rename future GitHub release artifacts to `computerpilot-mcp-v<version>-<target>`.
- Update the MCP display title and public-facing descriptions around the project's broader cross-platform computer-use and developer-automation scope.
- Refresh README discovery/landing content with the ComputerPilot MCP identity, search-oriented terminology, badges, use-case framing, and a faster quick-start path.
- Add package metadata, keywords, classifiers, and canonical project URLs for `computerpilot-mcp`.
- Rename the tunnel updater user agent and release manifest project identifier to `computerpilot-mcp`.

### Compatibility
- Keep the MCP protocol server identifier `ali_windows_agent_mcp` unchanged so existing client and Secure Tunnel configurations continue to work.
- Preserve historical v0.2.x release notes and artifacts under their original names; the new artifact naming contract starts with v0.3.0.

### Validation
- Re-run full tests, lint, type checking, platform validation, packaging smoke, and published-artifact inventory checks for the rebrand release.

## [0.2.10] - 2026-09-25

### Fixed
- Install the managed `tunnel-client-runtime-cloudflared` flavor in its own version/platform subdirectory so Windows upgrades can migrate while a legacy full-client executable from the same upstream version is still running, instead of failing with an access-denied error while replacing the live directory.

### Validation
- Add regression coverage that preserves a legacy full-client directory while installing the new managed flavor beside it.
- Validate the migration on a real Windows host while the legacy `tunnel-client.exe` process remains live.

## [0.2.9] - 2026-09-24

### Changed
- Stop tracking and redistributing upstream tunnel-client/Cloudflared binaries in the repository and project release artifacts.
- Make first tunnel-mode startup detect the host OS/architecture and download the latest verified official `tunnel-client-runtime-cloudflared` archive from `openai/tunnel-client`.
- Treat only the managed `.agent_state/tunnel-runtime` cache (or an explicit `MCP_TUNNEL_CLIENT_BIN` override) as a valid local tunnel runtime; legacy repository/root binaries are no longer fallback candidates.
- Make project packaging fail closed if an upstream tunnel runtime file is accidentally tracked at repository root.

### Fixed
- Honor the most recent failed-update timestamp even when a managed runtime metadata record already exists, preventing repeated network checks during configured failure backoff.

## [0.2.8] - 2026-09-24

### Fixed
- Normalize `CONTROL_PLANE_API_KEY` loading across bootstrap, Doctor, and Supervisor so UTF-8 BOM, UTF-16 LE/BE files, surrounding quotes, and incidental whitespace cannot turn a valid key into a malformed tunnel configuration.
- Handle control-plane key decoding failures safely and consistently instead of letting an unhandled Unicode decode error break startup or diagnostics.
- Centralize control-plane API-key normalization in the managed tunnel runtime path so every startup/health component uses the same resilient parsing rules.

### Validation
- Add regression coverage for BOM-prefixed, UTF-16, quoted, whitespace-padded, and decode-failure control-plane key inputs across bootstrap, Doctor, and managed tunnel runtime helpers.
- Full release validation evidence is recorded in `docs/V0.2.8-VALIDATION.md`.

## [0.2.7] - 2026-09-24

### Added
- Add verified managed Secure MCP Tunnel updates with official release discovery, exact OS/architecture asset selection, dual SHA-256 verification, binary-version validation, immutable publication, pinning/strict modes, offline fallback, and failed-check backoff.
- Add normalized Windows/Linux/macOS + amd64/arm64 platform detection and an explicit capability contract exposed through discovery and health.
- Add POSIX process ownership via dedicated sessions/process groups while preserving Windows Job Objects.
- Add POSIX `run_shell`, portable PowerShell detection, and Windows-only `run_cmd`.
- Add shared Python bootstrap plus executable `start_mcp.sh` for Linux/macOS while preserving `START_MCP.bat`.
- Add the portable `system` domain with Windows SCM/Registry, Linux package-manager/systemd/SysV, and macOS launchd/system-profiler/application adapters.
- Add shared cross-platform inter-process file locking for audit, project memory, recovery journal, and tunnel updater publication.
- Add platform-aware Doctor diagnostics and a release validation runner covering real launcher bootstrap, full Doctor, durable-job benchmark, and workflow restart/reconciliation soak.
- Add six-job CI across Windows/Linux/macOS on Python 3.10/3.12 plus a three-host Python 3.12 release gate.
- Add deterministic packaging for Windows amd64, Linux amd64/arm64, and macOS amd64/arm64 with embedded release manifests and `SHA256SUMS.txt`.
- Add guarded release automation that publishes only an exact `release: vX.Y.Z` main commit after Platform Release Validation, normal CI, and packaging smoke all succeed for the same SHA.

### Changed
- Gate Windows desktop/UIA and legacy Windows domains by host capabilities instead of importing/registering them on POSIX.
- Make tool catalogs, health checks, benchmarks, workflow restart checks, and lifecycle mutation contracts host-aware.
- Resolve the actual managed tunnel runtime before Supervisor startup instead of always launching the tracked v0.0.11 full client.
- Follow upstream tunnel profile/config precedence without depending on the full client's `profiles list` command.
- Treat the tracked v0.0.11 + Cloudflared set as a Windows amd64 offline fallback; POSIX release artifacts omit those Windows executables.
- Make startup Doctor and launcher benchmarks execute the actual host launcher.
- Load Win32 ctypes/subprocess/Registry dependencies lazily so POSIX import, Ruff, mypy, startup, and health remain clean.

### Fixed
- Treat the upstream tunnel-client dispatcher cancellation signature as a non-fatal panel warning while retaining actual ERROR/FATAL reporting.
- Remove platform-sensitive assumptions around fixed polling counts, CRLF character windows, Windows-only commands/catalog counts, audit close retry timing, durable-job completion timing, and supervisor drain scheduling.
- Put POSIX `run_shell` under the same lifecycle/recovery mutation guard as other mutating execution tools.
- Prevent the legacy `windows` domain from activating on POSIX merely because generic system service/software capabilities exist.

### Validation
- CI requires compileall, Ruff, mypy, startup, health, and full pytest on Windows/Linux/macOS with Python 3.10 and 3.12.
- Platform Release Validation additionally runs real launcher validation, full local Doctor, quick catalog/startup/resilience/jobs benchmark with durable jobs, and workflow restart/reconciliation soak on all three OSes using Python 3.12.
- Release Packaging Smoke builds all five target archives and verifies their `SHA256SUMS.txt`.
- Publication is idempotent and requires all same-SHA gates to succeed.
- Detailed evidence and platform limitations are in `docs/V0.2.7-VALIDATION.md`.

## [0.2.6] - 2026-09-24

### Improved
- Redesign the loopback control panel at `http://127.0.0.1:8766/` with a responsive dashboard for Supervisor/runtime start times and uptime, lifecycle/drain state, process RAM/start times, job status totals, state-storage breakdown, structured event filtering/search, dedicated error history, and raw logs.
- Extend the panel status API with structured recent events/errors, event/error counters, runtime generation and timing metadata, process memory/start metadata, job status counts, and cached storage-category totals.
- Standardize the local control panel on an English-only, left-to-right interface, including labels, status text, filters, confirmations, empty states, dates, numbers, and runtime messages.
- Make long-running durable jobs observable without long silent waits: `job_wait` now returns a default 5-second heartbeat plus bounded incremental stdout/stderr chunks and resumable byte cursors while preserving explicit short-timeout semantics.
- Replace sleep-based durable-job restart tests with explicit start/release handshakes, strengthen watchdog restart readiness checks, and exercise lease heartbeat/backoff behavior with accelerated deterministic timing while preserving production TTL and backoff bounds.

### Fixed
- Keep durable workflow jobs on the public JobStore contract end to end: submit, wait, cancellation, persisted external refs, result storage, deduplication, and request-key reconciliation now consistently use `job_id`.
- Preserve full-row job metadata such as output encoding when active rows are reconciled, while still letting authoritative concurrent terminal status win.
- Compare HTTP workflow checks against the received status, including expected 4xx and 5xx responses, instead of treating HTTP responses as network failures.
- Make HTTP reconciliation body hashing bounded: oversized bodies cannot falsely prove a SHA-256 postcondition, while status-only checks remain conclusive.
- Reconcile staged Git paths using NUL-delimited raw path output so Unicode filenames are compared literally instead of against Git's quoted representation.
- Validate and merge LSP workspace edits by canonical file path, preserve same-position insertion order, reject malformed/reversed/overlapping edits, and handle UTF-16 positions across empty/trailing lines, CRLF, surrogate pairs, and non-LSP Unicode line separators.
- Honor workflow cancellation received during retry backoff before starting another attempt.
- Keep workflow leases alive during retry backoff so short leases do not expire between attempts.
- Require per-file SHA-256 preconditions for LSP symbol renames so stale server ranges cannot be applied to concurrently changed files.
- Observe HTTP redirect status codes directly instead of following redirects before workflow checks and reconciliation.
- Make orphaned-job cancellation win a concurrent interrupted-state reconciliation once the cancellation request has already terminated the process.
- Include exact workflow inputs in idempotency identity for new workflows, while retaining compatibility for migrated legacy rows whose exact historical inputs were never persisted.
- Mark server health degraded when the standalone operation-recovery journal contains unresolved uncertain or pending mutations.
- Include workflow and workflow-operation IDs in generic recovery-journal mutation targets.
- Keep operator acknowledgment evidence stable in the immediate response even when the append triggers recovery-journal compaction.
- Remove first-open races in the Windows audit and project-memory interprocess locks: zero-length lock files are locked directly instead of seeding byte 0 before ownership is acquired.
- Serialize recovery-journal append and compaction across processes so concurrent runtime maintenance cannot lose pending or uncertain operation records.

### Validation
- Full pytest release suite: **611 passed** in 130.57s on isolated implementation commit a5b10df.
- Ruff: zero violations; mypy: zero issues across **173 source files**; compileall passed.
- MCP startup/health passed with **110 unique tools**, filesystem/terminal probes, zero unresolved workflow operations, and zero active workflow leases in isolated state.
- Quick benchmark: **38 passed**, **2 intentional opt-in skips**, **0 errors** across 40 result cases.
- Workflow soak: 300 workflows, 270 completed, 30 expected deterministic failures, 10/10 uncertain operations reconciled, 3/3 isolated MCP restarts healthy with 110 tools, 5/5 durable jobs succeeded, zero leaked leases/orphan rows, WAL reduced from 280,192 bytes to 0 after checkpoint, and 3.027 MiB RSS growth.
- Detailed release evidence is recorded in docs/V0.2.6-VALIDATION.md.

## [0.2.5] - 2026-09-20

### Workflow correctness and durability
- Separate exact durable execution definitions from bounded/redacted public workflow projections so display redaction and truncation never change what the executor runs.
- Fail closed for non-terminal legacy workflows whose exact execution payload cannot be recovered.
- Keep long-running workflow leases alive with heartbeat renewal and fencing; stale owners cannot publish checkpoints or remove a replacement owner's lease.
- Add persistent cooperative cancellation with a cancelling state, durable-job cancellation propagation, and preservation of side effects that completed before cancellation settled.
- Persist canonical reconciliation intent before supported mutations. Patch output hashes, Git index/commit identity, and durable-job request keys survive lost results without blind replay.
- Repair aggregate workflow/step state after restart from already-persisted succeeded, failed, or cancelled operation truth instead of turning known outcomes back into ambiguity.
- Replace fixed workflow durable-job status polling with version-aware waits and select queued workflows directly in oldest-first order.
- Add bounded workflow-history retention that prunes only safe completed/cancelled history while protecting active leases and unresolved evidence.
- Align workflow plan/start/dry-run contracts and fail fast for browser/desktop workflow actions that still require a runtime adapter.

### Language and Windows test hardening
- Remove caller-supplied executable commands from read-oriented MCP language tools; use the trusted discovered pyright language server command.
- Follow bounded LSP initialize/initialized/didOpen/request/didClose/shutdown/exit sequencing and reject oversized framed output before body accumulation.
- Require source SHA-256 guards before applying externally supplied LSP code-action edits.
- Isolate pytest temporary state from live .agent_state with an ignored repository-local .pytest-tmp root.

### Health and observability
- Add top-level and nested workflow DB bytes, workflow/operation/event totals, queued/running/uncertain counts, active lease counts, unresolved-operation counts, health_status, and degraded_reasons.
- Add configurable workflow history count/age limits, cleanup cadence, and workflow DB pressure threshold.
- Add deterministic workflow crash/concurrency gates, a reusable workflow soak runner, and workflow-scale benchmark cases at 10,000 history rows.

### Validation
- Full pytest regression suite: **554 passed** in 151.96s on isolated implementation commit cca939a.
- Ruff: zero violations; mypy: zero issues across **91 source files**; compileall passed.
- MCP startup/health smoke passed with **110 unique tools**, filesystem/terminal probes, and zero unresolved workflow operations in the isolated validation state.
- Complete quick benchmark: **38 passed**, **2 intentional opt-in skips**, **0 errors** across 40 result cases.
- Workflow-scale benchmark at 10k history: start 11.523 ms, status 1.829 ms, store reopen/startup 632.583 ms, read-only execute 118.335 ms, queue selection 3.285 ms, health summary 9.511 ms, and 1,635.533 DB bytes per workflow in the synthetic fixture.
- Workflow soak: 300 workflows, 270 completed, 30 expected deterministic failures, 10/10 uncertain operations reconciled, 3/3 fresh-process DB reopens, 3/3 isolated MCP restarts healthy with 110 tools, 5/5 durable jobs succeeded, zero leaked leases/orphan rows, WAL reduced from 280,192 bytes to 0 after checkpoint, and 3.266 MiB RSS growth.
- Detailed release evidence is recorded in docs/V0.2.5-VALIDATION.md.

## [0.2.4] - 2026-09-20

### Added
- Add evidence-based recovery tools with paginated history, explicit acknowledgment, and conclusive filesystem, Git, and process-identity postconditions.
- Add semantic Windows UI Automation with bounded locator traversal and fail-closed invoke, value, select, and wait operations.
- Add eight tool-catalog profiles plus progressive domain discovery and preferred-use recommendations while retaining `full` as the compatible default.
- Add SQLite-backed workflow state, optimistic version guards, restart recovery, allowlisted actions, bounded retry handling, and guarded built-in development workflows.
- Add resilience benchmarks for 1,000-operation recovery pagination, 1,000-node UIA traversal, and 100 durable workflow checkpoints.

### Safety and compatibility
- Never replay uncertain mutations or workflow steps automatically; interrupted side effects remain `uncertain` until reconciled or acknowledged with evidence.
- Require PID, creation time, and executable identity for process reconciliation to prevent PID-reuse false positives.
- Preserve the coordinate desktop tools and all previously published tool names; semantic UIA and smaller catalog profiles are additive.
- Reject arbitrary workflow commands and blind deployment; deployment requires an explicit project adapter.

### Validation
- Full pytest regression suite: **430 passed**.
- Ruff: zero violations; mypy: zero issues across **144 source files**.
- Compileall, startup, and MCP health checks passed with **106 unique tools** on version `0.2.4`.
- Quick benchmark: **28 cases passed**, zero errors; durable-job and browser launch cases were the two intentional opt-in skips.
- Real read-only Windows UI Automation smoke enumerated 13 top-level windows without mutation.

## [0.2.0] - 2026-09-20

### Added
- Add consolidated code-context lookup, transactional unified patches, conservative affected-test selection, and change-aware verification workflows for faster coding iterations on large repositories.
- Report normalized bounded diagnostics across syntax, Ruff, mypy, and pytest stages, with explicit full-suite fallbacks and fail-closed timeout or unavailable-tool outcomes.
- Add explicit Language Server Protocol queries and transactional semantic edits for multi-language code intelligence.
- Add guarded operational Git inspection and narrowly scoped branch, stage, commit, and restore workflows.
- Add unified Ruff, mypy, and pytest diagnostics plus durable, cancellable incremental validation watches.

### Validation
- Full pytest suite: 399 tests passed.
- Ruff: zero violations; mypy: zero issues across 122 source files.
- Compile, startup, and MCP health checks passed with 87 unique tools.
- Quick benchmark: 25 cases passed, zero errors, with the optional jobs and browser suites skipped unless explicitly enabled.

### Fixed
- Treat transient Windows process-table failures such as `WinError 1455` as degraded supervisor diagnostics instead of fatal runtime failures.
- Keep runtime cleanup resilient when `psutil` process enumeration is unavailable: tracked children are cleaned best-effort and the original `Popen` handle forcibly releases the runtime root so ports such as `127.0.0.1:8080` are not stranded by a failed cleanup pass.
- Make control-panel process snapshots tolerate `psutil`/OS inspection failures without breaking the panel request.

## [0.1.0] - 2026-09-16

### Milestone
- Mark the first optimized-architecture stabilization milestone after the `v0.0.11` baseline and the incremental `v0.0.12` through `v0.0.20` optimization releases.
- Add no new runtime feature in this milestone; the release is focused on performance regression testing, crash/restart recovery, concurrency/isolation coverage, and release validation.

### Stabilization
- Run the full performance profile with three runs per case across catalog/startup, output up to 100 MiB, Python AST/project analysis up to 10,000 files, search up to 100,000 files, durable jobs up to 50 concurrent submissions, browser pools/sessions up to 20 sessions, audit batching, backup retention, artifact retention, and durable-job history retention.
- Complete all **42** full-profile benchmark cases with zero errors and zero skips; comparison against the nearest stored baselines found no case exceeding the 1.5x regression gate.
- Expand recovery coverage so repeated runtime generations mark one incomplete mutation uncertain exactly once, and consecutive supervisor restarts preserve a single durable job without replay.
- Make the watchdog recovery fixture deterministic under load by keeping the recovered runtime heartbeat alive instead of relying on a one-shot heartbeat write.
- Expand concurrency coverage with a 64-operation/16-thread same-resource exclusion stress case and a four-process durable-job reservation race proving that admission never exceeds `max_running=4`.
- Close two pre-release validation gaps carried from the `v0.0.20` vision bridge: fix one Ruff line-length violation and restore the declared `str` type contract for text `read_file` calls after image-path detection.
- Harden atomic filesystem publication against transient Windows `Access denied`, sharing-violation, and lock-violation failures with bounded exponential retry; persistent/non-transient failures still propagate unchanged.

### Validation
- Full pytest regression suite: **343 passed**, zero failures/errors/skips/warnings on the final release candidate.
- Recovery-focused suite: **21 passed** after the new restart and uncertainty cases.
- Concurrency/isolation suite: **39 passed** across resource locks, durable-job scheduling, browser management, and project-memory concurrency.
- Atomic-edit stress: **4,000 concurrent surgical edits** across 80 batches completed with zero failures after the Windows replace hardening; the same stress reproduced a real `WinError 5` before the fix.
- Ruff: zero violations.
- mypy: zero issues across **101 source files**.
- compileall: passed for `core`, `tools`, `scripts`, `tests`, and both entry points.
- Startup check reports version `0.1.0`, **61 tools**, and unique tool names; health smoke passes filesystem and terminal checks.
- Full Doctor passes dependency imports, `pip check`, MCP filesystem/terminal smoke, browser imports, and a real disposable headless Chromium launch.

## [0.0.20] - 2026-09-16

### Added
- Extend the existing synchronous `read_file` tool so `delivery="auto"` on PNG/JPEG/WebP returns validated model-visible MCP image content instead of attempting a text decode.
- Add focused coverage for catalog-compatible image delivery through `read_file`.

### Changed
- Keep the reliable browser vision path independent of newly-added tool discovery: `browser_screenshot` returns a stable path and `read_file(path, delivery="auto")` exposes the actual pixels to ChatGPT vision.
- Keep `view_image` as the explicit image-reading tool for refreshed clients while reusing the same validation and bounded preview pipeline from both entry points.

### Validation
- Full pytest regression suite: **337 passed**, zero failures/errors/skips/warnings on the final run.
- Live ChatGPT end-to-end test rendered the `https://example.com/` browser screenshot through `browser_screenshot -> read_file(delivery="auto")`; the model visibly read `Example Domain` and the page copy from the returned pixels.
- Runtime health reports version `0.0.20`, **61 tools**, unique tool names, and normal resource pressure.

## [0.0.19] - 2026-09-16

### Added
- Add a read-only synchronous `view_image(path)` tool that validates PNG/JPEG/WebP files and returns protocol-native MCP `ImageContent`, allowing ChatGPT vision to consume local screenshots and image files directly.
- Add image validation before model-visible delivery so corrupt or unsupported files fail with compact tool errors instead of producing undecodable image blocks.
- Add focused MCP tests for `view_image` and the browser screenshot compatibility default.

### Changed
- Change `browser_screenshot` default delivery from `auto` to `path` for ChatGPT connector compatibility. The returned path is intended to be passed immediately to `view_image`; explicit `delivery="auto"` and `delivery="image"` remain available for MCP clients that preserve async image blocks correctly.
- Keep `desktop_screenshot` on direct `delivery="auto"` because live ChatGPT testing confirms its synchronous image result reaches the model as vision input.
- Avoid reading the full source image into memory before deciding whether an oversized `auto` delivery needs a bounded JPEG preview.
- Expand the typed MCP surface from 60 to 61 tools.

### Validation
- Full pytest regression suite: **336 passed**, zero failures/errors/skips/warnings on the final clean run.
- The pre-release full-suite investigation also exposed one unrelated durable-job timing flake on an earlier run; the isolated job-admission test passed immediately on rerun and the final full suite passed cleanly.
- Ruff: zero violations.
- mypy: zero issues across the checked source/test surface.
- Live `desktop_screenshot` from the connected ChatGPT session rendered the actual 3840x1145 desktop pixels, confirming end-to-end model-visible image delivery.
- Live browser testing confirmed the host-specific failure mode: async screenshot image content may surface as an opaque connector resource, while `delivery="path"` returns stable metadata for the `view_image` bridge.

## [0.0.18] - 2026-09-16

### Added
- Add protocol-native multimodal screenshot delivery for `browser_screenshot` and `desktop_screenshot`. Successful calls keep their existing structured metadata and now also return an MCP `ImageContent` block containing the actual screenshot pixels.
- Add `delivery="auto|image|path"` to both screenshot tools. `auto` is the new default, `image` forces original image bytes, and `path` preserves metadata-only behavior.
- Add `core/media.py` as the shared media-delivery primitive plus configurable `MCP_VISION_MAX_BYTES` (8 MiB default) and `MCP_VISION_JPEG_QUALITY` (88 default).
- Add focused media tests covering exact image payloads, metadata-only fallback, automatic large-image preview compression, and end-to-end MCP desktop screenshot content.

### Changed
- `delivery="auto"` sends the original screenshot when it is within the configured image budget and otherwise emits a bounded JPEG preview while retaining the original screenshot on disk at the structured `path`.
- Image base64 is kept only in the protocol-native image content block; structured output and audit metadata remain compact and do not duplicate pixel data.
- The typed MCP surface remains at 60 tools; multimodal delivery extends existing screenshot tools instead of adding a dispatcher or separate image tool.

### Validation
- Full pytest regression suite: **334 passed**, zero failures/errors/skips/warnings.
- Ruff: zero violations.
- mypy: zero issues across **101 source files**.
- compileall passed for core/tools/scripts and entry points.
- MCP health smoke passed with **60 tools**.
- Full Doctor passed in local-http mode including dependency imports, `pip check`, MCP filesystem/terminal smoke, browser imports, and a real disposable Chromium launch.
- A real Chromium MCP screenshot probe returned `content_types=['text', 'image']`; the `image/png` block decoded to the exact reported screenshot byte count. `server_health` reports version `0.0.18` with normal resource pressure.

## [0.0.17] - 2026-09-16

### Added
- Add Phase F1 bounded audit batching with a process-local queue, single writer thread, configurable batch/flush/queue limits, cross-process append serialization, and synchronous fallback when the bounded queue is saturated.
- Add size-based audit rotation/retention with configurable `MCP_AUDIT_MAX_FILE_BYTES` (default 8 MiB) and `MCP_AUDIT_KEEP_FILES` (default 5 rotated files in addition to the active log).
- Add repeatable `audit` cases to `scripts.perf_benchmark`, covering legacy synchronous and production batched writes with both 1-thread and 8-thread contention.
- Add Phase F2 background/coalesced backup retention with configurable `MCP_BACKUP_MAX_BYTES` (default 256 MiB), `MCP_BACKUP_MAX_AGE_DAYS` (default 30), and `MCP_BACKUP_CLEANUP_INTERVAL_SEC` (default 5 seconds). Age and byte cleanup preserve at least the newest restore point and protect the backup produced by the current successful write.
- Add repeatable `backups` benchmark cases for real backup-storage duplicate inventory and a synthetic 2000-file age/quota retention workload.
- Add Phase F3 disk-backed artifact retention with configurable age/count/byte limits (`MCP_ARTIFACT_MAX_AGE_HOURS=168`, `MCP_ARTIFACT_MAX_COUNT=512`, `MCP_ARTIFACT_MAX_BYTES=512 MiB`) and coalesced cleanup after artifact creation plus runtime startup maintenance.
- Add terminal durable-job history/output retention with configurable age/count/byte limits (`30 days`, `1000` terminal rows, `1 GiB` by default); queued, running, and orphaned rows are never eligible.
- Add repeatable `retention` benchmark cases covering the real artifact/job-storage inventory plus synthetic 5000-artifact and 2000-terminal-job cleanup workloads.
- Add Phase F4 schema-v2 project-memory records with stable IDs, item/project revisions, legacy `list[str]` normalization, and the existing 128 KiB compact-memory ceiling.
- Add per-record memory provenance (`source`, optional `source_ref`) and verification timestamps while keeping memory metadata non-authoritative with respect to runtime/tool safety policy.
- Add `expected_revision` optimistic concurrency to `memory_update`; stale writers receive `memory_conflict`, while destructive `replace=True` requires an explicit revision.
- Add Phase F5 centralized resource-budget reporting for AST cache, search snapshots, browser capacity/idle policy, durable-job admission/history, artifacts, backups, and audit retention.
- Add hard browser-capacity budgets with `MCP_BROWSER_MAX_SESSIONS=20` and `MCP_BROWSER_MAX_POOLS=6` defaults; concurrent session creation reserves capacity before asynchronous context/navigation work.
- Expand `server_health` with live RSS, cache/snapshot, browser, background-process, durable-job, artifact, backup, and audit usage plus per-resource value/max/unit/usage-ratio telemetry and overall pressure classification.

### Changed
- Destructive audit events for file deletion/move, process termination, durable-job cancellation, and supervisor runtime termination now use durable fsync-backed audit boundaries; normal MCP lifecycle shutdown explicitly flushes queued audit records. Audit payloads remain metadata-only.
- Filesystem backups are now copied to a temporary file, fsynced, and atomically published before the target replacement continues. Retention age uses the backup-event timestamp encoded in the filename instead of the source file's copied mtime.
- Content-addressed backup deduplication remains intentionally unimplemented after the F2 benchmark gate found only 95,960 bytes (0.2872%) of potential savings across the real 33.41 MB backup corpus, below the 1 MiB + 10% implementation threshold.
- Runtime lifecycle maintenance now schedules artifact and durable-job retention from the supervised MCP process rather than independent job workers, preserving Phase-E durable process ownership semantics.
- `job_output` now holds the same keyed stdout/stderr locks used by retention while reading row state and output, closing the terminal row-read/output-delete race. Terminal cleanup commits the DB-row deletion before removing its output directory so a crash can leave only a detectable orphan directory, never a live history row pointing at already-pruned output.
- Expired terminal-job rows no longer retain their idempotency keys indefinitely; reusing a key after its history record has been pruned may submit a new job.
- Legacy project-memory string arrays now load read-only as deterministic `source=legacy` records without rewriting the original file; the first successful update materializes schema v2 atomically while preserving semantic revision behavior.
- `memory_read` now returns record metadata and project revision, while `memory_list` reports schema/revision metadata for each readable project memory file.
- `server_health` resource collection is observational only: it reports bounded resource state without triggering cleanup, eviction, process termination, or policy changes. The optional incremental storage-counter architecture remains deferred because measured health scans stay below 100 ms on the current bounded corpus.

### Fixed
- Harden F1 audit rotation so a large queued batch is split on complete JSONL record boundaries instead of allowing the active segment to exceed its configured ceiling; serialize submit/close acceptance, make close timeouts observable/retryable, and fsync every retained segment at explicit flush/shutdown boundaries.
- Close the F2/F3 fresh-publication race by giving newly published backups and artifacts a short safety lease; artifacts are now copied to temporary files and atomically published only after the snapshot is complete.
- Synchronize finalized-artifact cache hits with retention and renew the artifact lease before returning a cached path, preventing cleanup from racing a successful cache hit into a dead path.
- Retry one durable-job submission when terminal-history retention removes the deduplicated row between the idempotency transaction and its follow-up status read, preserving the documented post-expiry reuse semantics.
- Reap detached durable-worker `Popen` handles in a daemon waiter without changing worker ownership, survival, or SQLite authority, eliminating long-running parent-handle leakage and Python `ResourceWarning`s.
- Close audit benchmark file readers explicitly so Windows validation runs do not retain file handles or contaminate cleanup/rotation measurements.
- Serialize the F4 optimistic revision check/merge/atomic-save sequence across independent MCP processes with hashed lock files under `.agent_state/memory_locks`, preventing two stale writers from both committing the same expected revision.
- Keep oversized structured-memory writes fail-closed before atomic replacement so `memory_too_large` preserves the previous memory file byte-for-byte; operational memory lock files no longer pollute the persistent `memory/` directory.

### Validation
- Phase F1 validation completed with **275 passing pytest tests**, Ruff with zero violations, mypy with zero issues across 91 source files, successful compileall, a passing 60-tool health check, and Full Doctor including a real disposable Chromium launch.
- The canonical 3-run F1 audit benchmark on commit `26cb41f` preserved all 20,000 records per sample. Single-thread median wall time improved from **2077.088 ms** (legacy synchronous) to **268.806 ms** (batched); 8-thread median improved from **2199.630 ms** to **396.403 ms**. The 8-thread caller p95 dropped from **4.4194 ms** to **0.2427 ms**.
- Phase F2 validation completed with **290 passing pytest tests**, Ruff with zero violations, mypy with zero issues across 93 source files, successful compileall, a passing 60-tool health check, and Full Doctor including a real disposable Chromium launch.
- The canonical F2 backup benchmark on commit `e8cf7a0` scanned 1429 real backups totaling 33,409,275 bytes and measured only 95,960 bytes (0.2872%) of deduplication savings, so the content-addressed dedup gate failed intentionally. The 2000-file synthetic retention case removed 1000 files by age and 500 more by quota, retaining 500 files / 1,024,000 bytes with zero errors and a satisfied quota.
- Phase F3 validation completed with **301 passing pytest tests**, Ruff with zero violations, mypy with zero issues across **97 source files**, successful compileall, a passing **60-tool** health check, and Full Doctor including a real disposable Chromium launch.
- The canonical F3 retention benchmark on commit `a2900da` measured the real corpus at 22 artifacts / 6,600,000 bytes and 4 terminal jobs / 539 output bytes. The 5000-artifact synthetic cleanup removed 4375 files and completed in **1121.777 ms**, leaving 625 files / 640,000 bytes. The 2000-terminal-job cleanup removed 1750 rows and completed in **1732.422 ms**, leaving 250 terminal rows / 512,000 output bytes while preserving all 3 queued/running/orphaned rows. A pre-batching calibration took roughly 14.9 seconds for the same job-history cleanup scale; 100-job transaction/lock batching reduced that cleanup cost by about eightfold.
- The dedicated post-F3 deep audit completed with **311 passing pytest tests**, Ruff with zero violations, mypy with zero issues across **95 source files**, successful compileall, a passing **60-tool** health check, and Full Doctor including a real disposable Chromium launch. Python `-X dev` integration runs are clean of the audit/job-worker handle warnings discovered during the audit.
- Cross-feature stress preserved **4000/4000 unique audit records** across 8 writer processes under rotation, retained all 12 concurrently-created fresh artifacts with zero temporary-file leakage, kept fresh backup publication safe before converging back to quota, and preserved queued/running/orphaned jobs across 3 concurrent history-cleanup passes. A 100-iteration finalized-artifact cache/cleanup race produced zero dead returned paths.
- The hardened F1 audit writer retained its performance gate after the correctness fixes: 20,000 events measured roughly **252.888 ms vs 2231.992 ms** synchronous at one thread and **289.107 ms vs 2335.559 ms** synchronous at eight threads while preserving every record and respecting the rotation ceiling.
- Phase F4 validation completed with **326 passing pytest tests**, Ruff with zero violations, mypy with zero issues across **96 source files**, successful compileall, a passing **60-tool** health check, and Full Doctor including a real disposable Chromium launch.
- The real legacy `memory/psychology_atlas.json` file remained byte-identical during read-only normalization and produced **115 stable `source=legacy` records** (46 architecture decisions, 34 important paths, 6 user preferences, 29 previous fixes). Materializing a copy as schema v2 produced a **37,041-byte** file from the original **18,839 bytes**, below the 128 KiB cap.
- Cross-process F4 acceptance launched two independent writers with `expected_revision=0`; exactly one committed revision 1 and the other returned `memory_conflict`. The oversized-memory acceptance also verified that `memory_too_large` leaves the previous file SHA-256 unchanged.
- Phase F5 validation completed with **330 passing pytest tests**, Ruff with zero violations, mypy with zero issues across **99 source files**, successful compileall, a passing **60-tool** health check, and Full Doctor including a real disposable Chromium launch.
- F5 live health sampling on the bounded state corpus measured **82.87 ms median**, **85.24 ms p95**, and **98.82 ms maximum** across 50 runs. At measurement time pressure was `normal`, with roughly 74 MiB RSS, 22 artifacts / 6.6 MB, about 35 MB of backups, about 3.4 MB of audit data, 4 terminal jobs, and no active browser/background/durable-job work.
- Browser budget acceptance verified both direct limit errors and concurrent pending-session accounting: a second logical session cannot oversubscribe `MCP_BROWSER_MAX_SESSIONS` while the first session is still navigating and not yet published.
- Phase F6 release-candidate soak completed three warning-clean cycles of the audit/backup/artifact/job-retention/memory/browser/MCP integration suites under Python `-X dev`, plus **20/20** independent fresh-process health startups exposing the full 60-tool surface.
- The F6 storage-growth soak ran **20 cycles** of repeated backup/artifact/job-history growth and cleanup. Backups and artifacts converged at or below **64 KiB**, terminal job output at or below **50 KiB**, and queued/running/orphaned rows remained present in every cycle.
- Full-scale F6 benchmarks revalidated 20,000 audit events, 2,000 backups, 5,000 artifacts, and 2,000 terminal job rows with zero retention errors. Batched audit medians were **307.320 ms** at one thread and **339.084 ms** at eight threads versus **2715.650 ms** and **3184.445 ms** synchronous; the live backup corpus still showed only **0.2722%** deduplication savings.
- Restart/recovery validation exposed and fixed two test-harness resource leaks (a crash-helper stderr pipe and HTTP error response sockets); the durable-worker/lifecycle/recovery/supervisor/launcher suite then completed warning-free under `-X dev`.
- Final `v0.0.17` release-candidate validation completed with **330 passing pytest tests**, Ruff with zero violations, mypy with zero issues across **99 source files**, successful compileall, a passing **60-tool** health check reporting version `0.0.17` and normal resource pressure, and Full Doctor including a real disposable Chromium launch.

## [0.0.16] - 2026-09-15

### Added
- Add Phase E1 durable-job state versioning. Every job row now carries a monotonic `version` exposed through status/list/output responses, forming the foundation for future `job_wait(after_version, timeout)` support.
- Add optional `queue_timeout_sec` submission semantics. The default remains no queue deadline; explicit queue expiry is stored separately from execution timeout and returns a terminal `timed_out` result.
- Add additive jobs database migrations: E1 introduced schema revision 2 with `version`/`queue_deadline`, and E2 advances to revision 3 with internal `launch_token`/`launch_started` reservation metadata while preserving existing rows and legacy idempotency fingerprints.
- Add Phase E2 process-safe durable-job admission with configurable `MCP_MAX_RUNNING_JOBS` (default `4`), atomic capacity-aware claims, and active-slot accounting that includes live orphaned commands.
- Add a lightweight SQLite-backed worker launcher that reserves only available capacity, recovers stale launch reservations, preserves independent per-running-job workers, and resumes queued work without introducing a shared resident job daemon.
- Add Phase E3 `job_wait(job_id, after_version, timeout)` as a bounded read-only long-poll over the authoritative monotonic job version. Wait timeout is capped at 300 seconds, timeout returns normal unchanged state, and an ahead-of-current version returns controlled `job_version_ahead` guidance.
- Add Phase E4 runtime lifecycle tracking (`RUNNING -> DRAINING -> STOPPING`) with a centrally enforced mutating-tool counter and private per-runtime control/status handshake for supervisor drain requests.
- Add Phase E5 metadata-only operation recovery journaling for supervised mutations. In-flight operations from a dead runtime generation become explicit `status="uncertain"` records; arbitrary mutations are never replayed automatically.
- Add the benchmark-gated Windows Job Object ownership backend for MCP-owned and durable-worker-owned command trees, with suspended assign-before-run spawning, kill-on-close cleanup, psutil fallback, and emergency `MCP_WINDOWS_JOB_OBJECTS=0` opt-out.

### Fixed
- Detect externally closed Playwright pages/contexts as stale sessions. `browser_open_page` now recreates the session context inside the existing healthy pool instead of retaining a dead page, while non-open operations return `browser_session_stale`.
- Distinguish a page/context closed during navigation from a disconnected Browser process so the controlled error code and retry hint describe the actual failure.
- Remove the old implicit 60-second queued-job interruption heuristic so queue waiting no longer consumes or conflicts with execution-timeout semantics.
- Prevent a worker from claiming a queued job after its explicit queue deadline, including races between worker startup and status reconciliation.
- Make concurrent JobStore schema initialization resilient to SQLite WAL setup contention and reject unsupported future jobs schemas instead of silently downgrading them.
- Prevent max-running slot leaks by reconciling dead running workers and finished orphaned commands before new admission decisions; capacity is derived from authoritative row state rather than a separate counter.
- Make queued cancellation atomic with admission so a cancel/claim race cannot produce an uncancelled running command.
- Preserve submitter-exit durability under bounded launching by synchronously launching available workers before `submit()` returns and having terminal workers kick queued successors before exit.
- Make durable-job output-directory setup idempotent so a concurrent deduplicated submit can kick the scheduler and pre-create the job directory without causing the original inserter to fail or truncate already-created output files.
- Reuse one process-local scheduler coordinator under concurrent scheduler kicks, and remove failed-to-start coordinators from the registry so thread-start failure cannot poison later recovery attempts.
- Reject new mutating MCP tools with retryable `runtime_draining`/`runtime_stopping` responses after the supervised runtime acknowledges drain, while allowing read-only calls to continue until cleanup.
- Require current-request drain acknowledgement plus `active_mutations=0` before user restart/stop cleanup, closing the race where a stale zero-count snapshot could otherwise be mistaken for a drained runtime.
- Retry lifecycle status publication on every valid control poll so transient Windows file-sharing contention cannot permanently lose the drain acknowledgement.
- Bound unhealthy-watchdog drain attempts separately from normal user restart/stop so a wedged runtime cannot block watchdog recovery indefinitely.
- Fail closed before a supervised mutation starts if its recovery-journal `begin` record cannot be durably appended/fsynced; tolerate a crash-truncated final record without allowing it to consume later recovery records.
- Prevent blind replay after watchdog/runtime failure: a side effect completed before an uncertain crash remains single-execution and is surfaced for reconciliation rather than reissued.
- Close Windows Job Object ownership when synchronous/durable command roots finish and proactively reap descendants of background roots even when no later `process_output` call occurs.
- Ensure Job Object setup/assignment fallback happens while the candidate process is still suspended, preventing double execution when nested assignment is unavailable on a host.
- Retry supervisor lifecycle-control atomic replacement across transient Windows sharing failures instead of abandoning a drain request on the first `os.replace` error.
- After a runtime has published at least one valid lifecycle status, keep the supervisor drain loop alive through transient status-read failures until the bounded deadline rather than treating the runtime as never-started.
- Bound the append-only operation-recovery journal with periodic compaction: completed history is discarded after the configured record threshold while pending and uncertain operations remain durable; compaction failure cannot turn an already-durable operation result into a retryable failure.

### Changed
- Browser benchmarks now report open latency, parallel-navigation latency, and cleanup latency for the 1/5/20-session cases, plus a dedicated background idle-eviction case with separate session and empty-pool reclamation timings.
- Refresh the README with an explicit completed-roadmap snapshot for Phases A-D (`v0.0.12` through `v0.0.15`), the benchmark-gated compact-tool decision, current post-D validation, and the next Phase E target.
- Document Phase E1 job timeout semantics explicitly: `timeout_sec` begins after command execution starts, while optional queue waiting uses its own deadline.
- Extend durable-job benchmarks with configured max-running, peak active-job, and peak queued-job details; short benchmark commands now remain alive long enough for admission behavior to be measurable.
- Extend the jobs benchmark with `job_wait` version-change, bounded-timeout, and 50-concurrent-waiter cases. E3 intentionally keeps adaptive SQLite polling with one reused connection per wait; Named Event/Pipe IPC remains deferred because the measured long-poll path does not justify the added recovery complexity.
- Increase the current typed MCP surface from 59 to 60 tools by adding the read-only `job_wait` API; this is an intentional Phase E feature addition, not the benchmark-rejected compact-tool profile from Phase D.
- Add configurable supervisor drain deadlines: `MCP_SUPERVISOR_DRAIN_SEC` defaults to 15 seconds for user restart/stop and `MCP_SUPERVISOR_WATCHDOG_DRAIN_SEC` defaults to 2 seconds for best-effort unhealthy-runtime recovery.
- Keep standalone/non-supervised MCP instances backward-compatible by making lifecycle mutation tracking managed only when the private supervisor control/status paths are configured.
- Expose a bounded `operation_recovery` summary through `server_health`, including uncertain and currently pending supervised mutations without journaling command/file/text payload bodies.
- Enable Windows Job Object ownership by default after the real-host gate; retain `MCP_WINDOWS_JOB_OBJECTS=0` as an emergency compatibility fallback and identify fallback execution as `psutil_fallback` in process results.

### Validation
- Real Chromium validation confirmed recovery from both externally closed Page and BrowserContext while preserving the same Browser pool.
- After installing the optional Playwright Firefox runtime on the validation host, the mixed 5 Chromium + 5 Firefox benchmark completed with exactly 2 Browser instances and 10 isolated contexts.
- Final post-D validation completed with 203 passing pytest tests, Ruff with zero violations, mypy with zero issues across 79 source files, successful compileall, a passing 59-tool health check, and Full Doctor.
- Phase E1 validation completed with 214 passing pytest tests, Ruff with zero violations, mypy with zero issues across 80 source files, successful compileall, and a passing 59-tool health check. The jobs migration was also validated against a transactionally copied real local database with all 4 existing rows/request keys preserved across schema 0 -> 2.
- Phase E2's initial worker-waiting design correctly capped 50 submitted jobs at 4 active jobs but still peaked at 3280.344 MiB / 155 processes, triggering the roadmap's lightweight-launcher gate. The final committed scheduler benchmark (`e9fc0b9`) kept the same 4-active-job cap and completed the 50-job case in 20817.842 ms at 491.629 MiB / 25 processes; a calibration run with cap 8 completed in 17955.369 ms at 748.305 MiB / 37 processes.
- Phase E2 final validation completed with 225 passing pytest tests, Ruff with zero violations, mypy with zero issues across 81 source files, successful compileall, a passing 59-tool health check, and Full Doctor including a real disposable Chromium launch.
- A post-E1/E2 hardening audit completed with 229 passing pytest tests, Ruff with zero violations, mypy with zero issues across 83 source files, successful compileall, a passing 59-tool health check, and Full Doctor. Additional live stress checks covered 48 concurrent duplicate submissions resolving to one job, 20 jobs submitted from 4 independent processes with an actual command peak exactly equal to cap 3, and a forced worker crash where the live orphaned child retained capacity until exit before the successor job started. A dedicated migration regression also verifies schema 2 -> 3 preserves existing version/queue-deadline state.
- Phase E3 validation completed with 239 passing pytest tests, Ruff with zero violations, mypy with zero issues across 82 source files, successful compileall, a passing 60-tool health check, and Full Doctor including a real disposable Chromium launch. MCP integration verifies `job_wait` does not block unrelated event-loop work and a second MCP client can follow a durable job by version after the first client disconnects.
- The committed E3 benchmark (`9b328f8`) measured one waiter waking 54.006 ms after an authoritative version update, a 200 ms wait timing out in 211.776 ms, and 50 concurrent waiters observing the same change with 46.787 ms wake latency, 75.164 MiB peak process-tree RSS, and no additional child process.
- Phase E4 validation completed with 247 passing pytest tests, Ruff with zero violations, mypy with zero issues across 84 source files, successful compileall, a passing 60-tool health check, and Full Doctor including a real disposable Chromium launch. Integration coverage includes a real `run_process` held active through drain, read-only access during drain, a real supervisor restart requested mid-mutation that waits for completion before cleanup, bounded watchdog fallback, durable-job restart survival, mutating-annotation guard coverage, and transient lifecycle-status publish retry.
- Phase E5 recovery tests cover durable `begin/result/uncertain` transitions, fsync failure before dispatch, crash-truncated journal tails, metadata-only records, health visibility, and a real watchdog restart where the side effect occurs exactly once and the interrupted operation becomes `uncertain` rather than being replayed.
- Phase E5 Windows Job Object integration passed on the real Windows host even though the MCP process itself was already inside a Job Object. Parent/grandchild kill-on-close, synchronous descendant cleanup, background root-exit cleanup, durable-worker crash cleanup, runtime-owned cleanup, and no-double-execution fallback paths all pass. A 30-run no-op calibration measured ordinary `Popen` at 36.166 ms median / 40.781 ms p95 versus 55.670 ms median / 56.384 ms p95 for suspended Job Object ownership, a 19.505 ms median fixed overhead accepted for deterministic process-tree ownership.
- Phase E5 final validation completed with 261 passing pytest tests, Ruff with zero violations, mypy with zero issues across 88 source files, successful compileall, a passing 60-tool health check, and Full Doctor in local-http mode including a real disposable Chromium launch.
- A dedicated post-E1–E5 hardening audit completed with **267 passing pytest tests**, Ruff with zero violations, mypy with zero issues across 90 source files, successful compileall, a passing 60-tool health check, and Full Doctor including a real disposable Chromium launch. Live stress checks reconfirmed 20 jobs from 4 independent submitter processes with an actual-command peak exactly equal to cap 3, 16 independent duplicate submitters converging to one job/one side effect, 1/10/50-job benchmark success with peak active jobs capped at 4, and 50 concurrent `job_wait` callers observing the same authoritative version. A synthetic 10,001-record / 1.84 MiB recovery journal compacted to 2 records / 453 bytes while preserving the uncertain operation, and a force-killed `safe_refactor` after the file write but before validation was recovered as `uncertain` without automatic replay.
- Phase E6 release-candidate validation passed a focused **71-test** crash/restart/recovery suite. The canonical 3-run jobs benchmark on audit commit `8e06fee` completed all 1/10/50 concurrent job cases successfully with `MCP_MAX_RUNNING_JOBS=4`; the 50-job median was **18.370 s** with peak active jobs **4**, peak process-tree RSS **509.648 MiB**, and peak process count **25**. The 50-waiter `job_wait` case observed version 2 across all waiters with **76.823 ms** wake latency, **75.387 MiB** peak RSS, and no additional child process.

## [0.0.15] - 2026-09-14

### Added
- Add shared Playwright browser pools keyed by browser engine, headless mode, and launch-affecting configuration while keeping one isolated `BrowserContext` per session.
- Add configurable idle reclamation for browser sessions/contexts (`MCP_BROWSER_IDLE_SEC`, default 900 seconds) and empty pools (`MCP_BROWSER_POOL_IDLE_SEC`, default 120 seconds).
- Extend browser benchmarks to report Browser-instance count, active-context count, pool configuration, and the 1/5/20-session scale points; full profile also attempts a mixed Chromium/Firefox case.
- Add browser lifecycle/hardening coverage for context isolation, transactional migration, active-operation cleanup exclusion, pool attach races, launch retry, process disconnect, concurrent recreation, and disconnect during context creation.

### Changed
- Closing one browser session now closes only its context instead of terminating a Browser shared by other compatible sessions.
- Reopening a session with an incompatible browser configuration is transactional: the existing context remains available until the replacement has opened and navigated successfully.
- Browser cleanup is single-flight, tracks monotonic last-use timestamps, protects in-flight context attachment with pending-context accounting, and reclaims an empty pool only after its own idle grace period.

### Fixed
- Prevent idle cleanup from evicting a Browser pool in the gap between pool acquisition and `new_context()` attachment.
- Invalidate disconnected Browser pools, mark dependent sessions stale, return a specific stale-session error for non-open operations, and allow a later `browser_open_page` to recreate a healthy compatible pool.
- Prevent launch/context/navigation failures from publishing half-created sessions or poisoning future pool creation.
- Keep cleanup progress resilient when stale context or Browser close operations fail.

### Validation
- 198 pytest tests passed on Windows; Ruff passed with zero violations; mypy passed across 79 source files; compileall passed.
- The 59-tool MCP health check passed. Full Doctor passed in `local-http` mode using the project `.venv`, including dependency checks, `pip check`, MCP/filesystem/terminal smoke, Playwright import, and a real disposable Chromium launch. The quick benchmark profile also completed successfully.
- On the local Windows benchmark host, the 20-session Chromium case changed from 20 Browser instances in `v0.0.14` to 1 Browser instance plus 20 contexts in `v0.0.15`.
- In the same one-run 20-session comparison, elapsed time changed from 2606.737 ms to 1272.600 ms, peak process-tree RSS from 3757.762 MiB to 1506.699 MiB, and peak process count from 83 to 26.
- The mixed Chromium/Firefox benchmark is skipped on this host because the optional Firefox Playwright runtime is not installed.

## [0.0.14] - 2026-09-13

### Added
- Add a bounded, version-aware Python metadata cache keyed by canonical path, `mtime_ns`, and file size, with configurable LRU file/byte budgets.
- Add per-path parse single-flight so concurrent project-intelligence requests share one stable parse while unrelated files remain concurrent.
- Invalidate Python metadata after successful MCP file mutations, including recursive move/delete cases, while retaining stat-based detection for external edits.
- Add `search_files` `count_mode="none"` for traversal-order streaming name-search pages without an exact total count; the backward-compatible default remains `count_mode="exact"`.
- Add opt-in immutable disk-backed search snapshots with opaque cursors, query fingerprint binding, atomic publication, TTL expiry, and count/byte quotas.
- Add search benchmark cases for streaming first-page latency, snapshot creation, and zero-rescan snapshot continuation.

### Changed
- Exact name search now matches while walking instead of first materializing every scanned path, while preserving global path sorting and exact-count semantics over the bounded scan.
- Raise the default Python metadata file-count budget from 1,024 to 10,000 after large-project benchmarking; the 64 MiB byte cap remains the primary memory safety bound.
- Durable-job status/list queries fetch only reconciliation/public fields; workers skip redundant store initialization and reuse one runtime SQLite connection.
- `job_output` follows `MCP_OUTPUT_DEFAULT`, and finalized artifact descriptors use canonical Windows source identities for cache reuse.

### Fixed
- Prevent an in-flight Python parse invalidated by a concurrent mutation from returning or republishing stale metadata; retries now coalesce per canonical path until a stable version is observed.
- Move project-cache invalidation immediately after successful filesystem mutation and invalidate failed `safe_refactor` rollback paths so transient content cannot survive in metadata caches.
- Keep pytest temporary/cache state under ignored `.agent_state/` to avoid Windows temporary-directory cleanup failures and repository cache permission warnings.

### Validation
- 178 pytest tests passed on Windows; Ruff passed with zero violations; mypy passed across 74 source files; compileall passed.
- The 59-tool MCP health check passed; full Doctor passed in `local-http` mode and the subsequent fingerprint-only check succeeded.
- With the final 10,000-file metadata-cache default, the 10,000-file `find_function` benchmark median was 6,299.379 ms versus 9,196.297 ms with the earlier 1,024-entry budget; 10,000 cached metadata entries occupied about 11.5 MB under the 64 MiB byte cap.
- At 10,000 search files, median exact name search was 786.797 ms, streaming first-page search was 7.123 ms, snapshot creation was 915.792 ms, and snapshot page two was 0.627 ms with zero filesystem rescan.
- At 100,000 search files, median exact name search was 7,473.454 ms, streaming first-page search was 9.191 ms, snapshot creation was 8,323.974 ms, and snapshot page two was 0.642 ms with zero filesystem rescan; the snapshot was 17,900,337 bytes under the 128 MiB total snapshot budget.

## [0.0.13] - 2026-09-12

### Added
- Add keyed resource locks with Windows path canonicalization, stable multi-path ordering, and cleanup after success or failure.
- Add full startup Doctor fingerprinting with fail-closed invalidation and explicit content-search backend diagnostics (`content_search_backend`, `ripgrep_path`, `ripgrep_version`).
- Add bounded `delivery="auto"` output policy behind `MCP_OUTPUT_DEFAULT=auto`, with bounded previews, byte cursors, artifact descriptors, and configurable inline/preview thresholds while preserving explicit legacy inline behavior by default.
- Add short/slow TTL caches plus single-flight refreshes for expensive control-panel status components.

### Fixed
- Protect filesystem read-modify-write mutations and project-memory updates from same-runtime lost updates.
- Replace the browser-wide navigation lock with per-session locking so independent sessions no longer serialize network navigation.
- Correct Phase A benchmark fidelity so startup exercises the real bootstrap validation path and large output preserves the current default inline behavior.
- Measure peak RSS and I/O across the benchmark process tree so durable job workers and browser processes are included.
- Serialize the complete wire-style tool catalog and enforce search correctness expectations.
- Add a real `find_function` project lookup benchmark alongside raw AST parsing and age-bounded cleanup for stale benchmark temp directories.

### Changed
- Reuse one `JobStore` per MCP server registration and remove list-time N+1 job queries.
- Reuse a dedicated SQLite connection inside each durable worker and reduce cancellation polling frequency while keeping sub-second cancellation checks.
- Reuse finalized output descriptors instead of copying and hashing the same final artifact repeatedly.
- Split normal startup into a cached fast preflight and an explicit full Doctor path while preserving dependency, MCP/filesystem/terminal, optional-browser, search-backend, and Tunnel checks on full validation.
- Split opt-in tool profiling into validation, queue/dispatch wait, tool body, result conversion, request pipeline, and serialization phases.
- Coalesce timing JSONL writes through a bounded background writer to reduce observer I/O on the tool hot path.

### Validation
- 134 pytest tests passed.
- Ruff passed with zero violations.
- mypy passed across 69 source files.
- compileall and the 59-tool MCP health check passed.
- A 100 MiB command under auto delivery retained the full 104,857,600-byte artifact while keeping the structured response at about 67 KiB.
- After a successful full validation, repeated launcher fast-path runs measured about 0.84-0.90 seconds in the Phase A benchmark harness.
- The 20-session browser benchmark measured about 3.64 seconds versus the Phase A baseline of about 5.93 seconds; durable-job stress remained roughly flat as expected because this release targets DB/query churn rather than worker-count reduction.

## [0.0.12] - 2026-09-12

### Added
- Opt-in structured performance timing for MCP requests, tool bodies, process phases, output delivery, and artifact snapshots.
- Repeatable quick/full benchmark harness for catalog, startup, output, AST, search, durable jobs, and optional browser sessions.
- Benchmark tests plus latency, RSS, I/O, and serialization measurements.

### Changed
- Project MCP version metadata now follows the public release series and is 0.0.12.
- README documents timing and benchmark workflows.

### Validation
- 54 pytest tests passed.
- Ruff passed.
- mypy passed across 54 source files.
- compileall passed.
- Quick benchmark, 1/10-job benchmark, and one Chromium benchmark were validated.

## [0.0.11] - 2026-09-11

### Added
- Initial public Windows Developer Agent MCP baseline with 59 registered MCP tools.
