# ComputerPilot MCP release completion plan

Date: 2026-12-07. Scope: PR #125 (split-runtime maturity) and PR #126 (opt-in unified authority). Do not cut over production state or advertise tenant isolation. Windows and Linux remain supported release targets; native desktop UIA is Windows-only. No Windows Sandbox or macOS acceptance claim.

## Execution rules

- Separate worktrees and focused commits; never modify the live installation, credentials, or user configuration as an acceptance fixture.
- Use the exact clean candidate SHA and dependency inventory in evidence. A passing historical SHA is not a pass for new source.
- Test first where possible, then broaden to full platform CI. Preserve frozen contracts, resource quotas, error semantics, and tests; no silent threshold increases or dependency downgrade to hide advisories.
- An external side effect is not a SQLite transaction. Unknown outcomes are quarantined; no automatic replay.
- Gate status: OPEN, VERIFIED (specific evidence), BLOCKED (explicit reason), or NOT APPLICABLE (stated scope). Only mark a gate verified after its acceptance evidence exists.
- Record real failures and skips. No release, registry publication, or production migration before the applicable gates pass.

## 1. Regression / cross-platform CI (P0)

- [x] Reproduce SDK 2.2 catalogue regression; use the existing canonical typed output model schemas on the native public list-tools boundary. Preserve SDK call validation and external descriptors. Test duplicate registration/removal, response mutation isolation, real MCP client catalogue, unchanged P08 budget.
- [x] Windows focused regression: 128 passed, 2 skipped; Ruff, Mypy (369 source files), complexity budget, actual stdio health all passed. Full profile 204328 compact UTF-8 bytes / 157 tools, before fix 216004 bytes for the same non-batch configuration.
- [ ] Exact-head CI on Windows/Linux and Python 3.10/3.12; Native Backend Acceptance all advertised architecture targets; packaging, MCPB clean install and platform validation. Keep logs and report skips. Windows job budget 30m already set to avoid previous 15m timeout.
- [ ] Re-run if any source changes; no merging based on partial status.

## 2. Security and authorization (P0)

- [x] Upgrade vulnerable locked versions of MCP, OpenTelemetry API, pypdf and Pillow on Python >=3.11. OSV audit before/after and reproducer are tracked.
- [ ] Resolve remaining Pillow 12.3/Python 3.10 advisory matches. No patched 12.x version observed. Verify upstream backport if available or explicitly approve a supported minimum Python 3.11 transition (update all manifests/launchers/CI/docs, keep legacy releases honest). Do not silently drop Python 3.10 or call it secure.
- [ ] Verify all runtime, optional browser/Windows, native and distribution dependencies against current advisory sources; evaluate reachability, record residuals. Fail closed on network/incomplete results.
- [x] Local Secure Tunnel acceptance: official v0.0.22 Go proxy, discovery-only limited bearer, disabled OAuth discovery for the static-bearer fixture, no fallback Authorization. Clean bd22586 passed concurrent/reconnect matrices, missing/invalid/duplicate rejection, real owner synthetic file effect and observer denial/health. [Evidence](../security/evidence/2026-12-07/tunnel-local-identity-matrix.json).
- [ ] Hosted Secure Tunnel acceptance with separately provisioned test identities, connector-specific bearer forwarding, rotation and reconnect. No production key disclosure; no shared fallback owner token.
- [ ] Decide authorization model before implementing grants beyond metadata. Enforce per-client resource ownership on jobs/workflows/browser/artifacts and path policy consistently, including alternate routes and recovery. No claims of OS isolation unless separate accounts/sandbox verified. Full-access owner has host-account permissions.
- [ ] Independent human security reviewer or independent authorized audit: threat model, authorization, filesystem links/ACLs, transport/session boundaries, process lifecycle, unsafe external providers. Triage findings, fix and re-test. Self-review/OSV scan does not satisfy this gate.

## 3. Unified execution authority (P0, PR #126 only)

- [x] Isolated schema 1003, atomic fresh/inherited admission, dispatch barrier, ordinary fresh-job settlement, linked queued cancellation, dead-worker pre/post barrier transition, unresolved output retention; offline history/output-copy rehearsal with SHA-256.
- [ ] Verify exact current source across Linux/Windows: stale worker and inherited parent identity, process tree death, cancellation races before/after dispatch, failed settlement, capacity quarantine, retention/recovery order, multi-worker scheduling, schema mismatch and old-writer fencing.
- [ ] Complete safe offline migration inventory for general artifacts/memory/audit/related persisted state; reject active/uncertain rows and unsafe paths. Verify hashes, counts, foreign keys, output retrieval, state references and rollback to pre-upgrade snapshot. Fencing requires stopping all sharing writers, not merely renaming DB files.
- [ ] Verify supervisor/managed transport integration and state path policy in a disposable instance; no production cutover until acceptance. Preserve split runtime default until explicitly approved.
- [ ] Define and document exact migration and rollback procedure, including the distinction between pre-cutover rollback and divergent history after new writes.

## 4. Reliability and duration (P0/P1)

- [x] One-hour hosted split-runtime gate and prior local continuous evidence; interrupted 72h attempt ended after 106 completed cycles, with partial cycle 107. Preserve it; do not auto-resume a partial cycle.
- [x] Implement schema-3 unified-mode duration harness, mode-bound resume, bounded sessions, exclusive-create job effect verification and real-worker test. Focused split/unified soak suite: 10 passed; full Ruff, Mypy (380 source files), complexity budget passed.
- [ ] Repeat 1h on exact candidate in each authority layout; record full journal and completion footer.
- [ ] Run 24h and 72h on dedicated stable hosts, exact SHA, pinned dependencies, fresh roots, append-only fsynced journal. Use clean segment boundaries for resumable cumulative testing if needed; explicitly distinguish cumulative from uninterrupted duration. A continuous gate requires one actual elapsed session. Neither a short test nor downtime counts toward it.
- [ ] Capture fault injection: owned process kill, reconnect, network loss, cancellation, stale leases, cleanup, no duplicate execution; track latency, RSS/process-tree RSS, DB/WAL/output sizes, unresolved effects and orphan/leak counts.
- [ ] Acceptance: footer with target elapsed time, verified completed cycles, zero unexpected leaks/orphans, bounded retention and memory safety, no hidden failure. Preserve raw evidence if run is interrupted.

## 5. Performance and comparisons (P1)

- [x] Existing clean Windows/WSL2 benchmark and equivalent filesystem comparison; note differences in source, environment and tool coverage.
- [ ] Re-run exact release candidate on dedicated hosts, >=3 repetitions, cold/warm startup, catalogue size, output 1 KiB/1 MiB, 1/4/8 concurrent reads and durable batch/capacity. Capture p50/p95, throughput, RSS, errors and input parameters. Pre-register thresholds before results; no cherry-picking.
- [ ] Pin Desktop Commander and Playwright MCP versions; verify the same synthetic read/browser fill/click/extract operation, protocol and concurrency, output equality. Measure only equivalent capabilities; explicitly report unsupported operations and slower cases.
- [ ] Improve observed bottlenecks without breaking contracts, auth, durability, or output correctness; compare before/after same host.

## 6. Clients and product demos (P1)

- [x] Codex config acceptance, Claude Code connected, real stdio client and synthetic coding/browser/document/durable job demos. Windows window discovery only.
- [ ] Codex, Claude Code and Cursor actual tool invocation against isolated read-only fixture; capture client version, exact config form, actual server dispatch proof and correct result. Cursor must be available; don't claim success from config syntax alone.
- [ ] Real Windows UIA owned fixture: discover, locate, invoke/set value, verify observable effect and cleanup; no manipulation of personal desktop applications. Browser/document/durable scenarios re-run on supported platforms with required optional components.
- [ ] Clean installation/upgrade in fresh Win/Linux environment, uninstall and persistent state checks, native optional requirements, actionable failure diagnostics. No Windows Sandbox prerequisite.

## 7. Product documentation and distribution (P1)

- [x] README and evidence-first documentation, deterministic MCPB build, official schema validation, clean package extraction and read acceptance on both platforms.
- [ ] Update README, installation, security, architecture, examples, comparison, troubleshooting, release notes and docs index from final evidence; describe limits honestly. Validate all links, commands and exact published package digests.
- [ ] Validate MCPB on supported clients, Registry server.json identity/namespace, package URL and SHA-256. Official publishing needs a supported hosted immutable artifact and authorized publisher identity. Never embed credentials.

## 8. Final release (P0 gate)

- [ ] Review exact source against all applicable acceptance gates; independent audit findings disposition, dependency security policy and OS/transport support claims approved.
- [ ] Integrate PR #125 before #126, unless architecture is intentionally held as a documented experimental preview. Avoid duplicating stacked changes; preserve history and verify base/head. Resolve overlapping #122-124 only after confirming equivalent changes.
- [ ] Bump a new available release version consistently (source, lockfile, manifests, docs); build twice and compare artifacts, clean extraction, SHA256SUMS, actual runtime check, no private paths or state in release.
- [ ] Merge only verified changes, tag exact main SHA, publish GitHub Release, verify downloaded bytes, then publish official Registry entry and verify retrieval/installation.
- [ ] Publish final validation report with source/release SHA, CI run IDs, raw benchmarks, soak journals and remaining explicit limitations. Do not equate packaging success with security clearance.

## External blockers

A real 72-hour uninterrupted run requires at least 72 elapsed hours on an available stable host. Independent review needs a reviewer outside this implementation session. Hosted tunnel and Registry need authorized test/publisher identities. Cursor requires an actual installation/available client. Missing prerequisites are blockers, not fake passes.

## Next actionable order

First land and verify the SDK catalogue fix. In parallel prepare isolated duration acceptance and review auth/recovery risks. Resolve Python 3.10 security policy before final release, complete unified-mode soak and migration on disposable state, then client/competitor acceptance, documentation, and release gates.

## PyPI distribution follow-up

- [x] Pending publisher registered by maintainer and dedicated GitHub pypi environment restricted to main.
- [x] Staged wheel/sdist with Python >=3.11, Pillow >=13, explicit state and observer default; clean Windows and Ubuntu WSL2 Python 3.12 stdio read and real durable-job acceptance using the same wheel; Twine strict metadata passed for both artifacts.
- [ ] Complete clean Windows/Linux package CI, same-SHA release gates and first OIDC upload; verify package metadata and digests on PyPI before advertising an install link. The existing source Python 3.10 compatibility risk is not cleared by the separate wheel policy.
