# Execution engine hardening: validation record

Date: 2026-12-07. Windows 10 Enterprise development host, eight logical CPUs and approximately 16 GB physical RAM. Measurements are from isolated fixtures, not a production workload or a comparison against an older build.

## Delivered scope

- Default full profile remains unsandboxed within the running OS account. Observer and optional Windows Sandbox guest-launch profiles deny host dispatch and external extensions as documented in SECURITY.md.
- Shared cooperative resource authority for foreground commands, background commands, trusted repository-scoped Git mutations, and durable jobs; independent DAG resource/capacity/attempt binding is atomic in the workflow database.
- Schema v13 per-dispatch ledger retains pre-spawn intents and root identity evidence. Cleanup settles only proven owned descendants; uncertainty remains fenced.
- Native job resource activation and job-capacity admission share one transaction. Worker reservation and durable job history still use the separate jobs database.
- Shared opt-in adaptive launch cap, independent command/control/wait thread budgets, job execution phases, and health schema-compatibility reporting.
- Isolated pytest state and memory; measured C901 regression gate; CI soak against retained workflow state.

## Validation

The complete local pytest run initially reported 3,074 passed, 39 skipped, and seven failures. The failures were investigated and corrected: nested verification cancellation settlement, restricted profile discovery (two cases), expired runner deadline, and isolated tunnel fixture roots (three cases). Subsequent focused runs included 176 passed / 3 skipped, 77 passed / 2 skipped, and a final 175 passed. The new benchmark latency tests passed. These sets overlap and are not additive unique-test counts. A second complete local pytest run after all corrections has not been performed.

Ruff and mypy passed for the repository; the complexity budget records 34 existing functions above McCabe complexity 25, with zero observed regressions relative to that initial baseline. This is a regression gate, not evidence that all legacy complexity has been removed.

### Real independent job capacity matrix

Each case submitted the same 32 lightweight independent commands in its own job/resource database. All 160 commands completed successfully. No production capacity was changed.

| Configured cap | Wall time (s, including benchmark child startup) | Jobs/s (batch) | Peak observed dispatched | P95 completion (s) | P95 queue-to-spawn (s) | Minimum sampled host available RAM (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 81.281 | 0.406 | 1 | 74.828 | 72.128 | 8200.219 |
| 4 | 44.734 | 0.752 | 4 | 39.458 | 33.674 | 7997.156 |
| 8 | 27.328 | 1.266 | 7 | 22.327 | 21.644 | 7758.363 |
| 16 | 22.844 | 1.524 | 11 | 15.599 | 14.900 | 7458.020 |
| 32 | 17.360 | 2.077 | 11 | 10.423 | 9.339 | 6691.422 |

P95 uses nearest-rank observations from persisted creation/terminal timestamps and recorded process creation times; all 32 queue samples were available in each case. Peak dispatch is sampled, not an exact simultaneous process census. Host available memory is not isolated process RSS. One run per cap is insufficient to establish a performance SLA or production optimum. Keep the existing default launcher cap of eight and adaptive mode opt-in.

### Larger recovery soak

300 workflows: 270 completed, 30 intentionally failed, 10 uncertain operations reconciled. Three fresh MCP processes each observed the same 300 retained workflows and 157 unique Windows tools. Sixteen durable jobs succeeded; active jobs, leaked leases, orphan operations and orphan events were zero. Retention removed 170 eligible completed rows. RSS growth during this short run was 3.602 MiB. This is not a one-hour, 24-hour or 72-hour soak.

## Remaining boundaries

- Windows Sandbox launcher was absent on the development host; generated configuration and fail-closed dispatch were tested, but real guest isolation/boot/output were not verified. The guest launcher is not a transparent full MCP-in-guest transport.
- No per-client identity/authorization architecture or independent penetration-test certification is claimed.
- Worker reservation and job history still occupy a separate SQLite database; cross-file crash atomicity is not claimed. A full single-authority migration needs explicit migration and rollback design.
- Managed process roots and verified descendants are tracked; arbitrary escaped/unobservable descendants cannot be asserted dead. Control-thread isolation does not guarantee latency under database/OS saturation.
- Long-running soak, statistically repeated performance comparison and Linux acceptance of the final commit require separate observed results. CI includes the short recovery soak and complexity regression gate.
- No release tag, version bump, production profile change or supervisor restart is implied by these source changes.

## Duration soak harness

The opt-in development command `python -m scripts.duration_soak --root <new-empty-directory> --duration-sec 259200 --interval-sec 60` repeats real recovery cycles against the same disposable workflow/job databases. It strips ambient runtime configuration before importing the engine, uses unique per-cycle idempotency keys, checks retained workflow counts after runtime restart, validates job settlement and retention, and records sample-based cumulative RSS growth. The JSONL report includes the source commit, completed cycles and actual elapsed milestones at one, 24 and 72 hours. A missing milestone or terminal success is not a pass. Run from a clean Git checkout; do not point at live state.

This exercises workflow/job recovery with repeated MCP restarts, not 72 hours of uninterrupted GUI, browser or tunnel traffic. It does not merge the two SQLite authorities or establish a multi-client security boundary. Long-duration results must be recorded separately from smoke evidence.


## Offline unified-authority rehearsal (not a runtime cutover)

`python -m scripts.authority_rehearsal --source-dir <offline-copies> --output-dir <new-private-directory> --confirm-offline-copies` builds an isolated, deliberately non-runnable SQLite candidate from the current jobs and workflow schemas. Stop every writer before taking both copies; SQLite backup is consistent per file, not across two live WAL files. This command does not stop writers, prove host quiescence, migrate the active runtime, copy job artifacts, or change configuration. Do not point it at the active state directory. Keep both copies and the candidate private because job specifications can contain sensitive data.

The rehearsal preserves workflow history, job rowids and idempotency data, validates database integrity and foreign keys, refuses pending/active/unresolved execution evidence and unknown source schema versions, and never overwrites an existing destination. The candidate uses a deliberately incompatible schema version so neither current store can activate it accidentally.

The production cutover still requires a shared runtime connection contract, atomic job/claim/dispatch transitions, crash recovery and old-runtime fencing, migration of artifact references, and a fresh full acceptance/soak cycle. Merely combining tables does not fulfill the single transactional authority milestone.
