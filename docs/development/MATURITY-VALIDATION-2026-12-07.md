# Engineering and product maturity evidence (2026-12-07)

## Scope and reproducibility

Baseline GitHub commit: 689c0a167fa13c191d9d04b291d080bcf8e6f69d. Initial measurements: uncommitted changes in an isolated worktree based on this commit. No production restart or release. All experiments use disposable fixtures and local state. Results are not security certification.

Hosted baseline CI: [matrix](https://github.com/dibbed/computerpilot-mcp/actions/runs/47828620120), [package](https://github.com/dibbed/computerpilot-mcp/actions/runs/47828620253), [native](https://github.com/dibbed/computerpilot-mcp/actions/runs/47828620238), [platform](https://github.com/dibbed/computerpilot-mcp/actions/runs/47828620037). These do not validate the candidate.

## Audit findings and changes

| Concern | Evidence and residual risk |
| --- | --- |
| Process ownership | Windows Job Objects and POSIX process groups have different guarantees. Ownership and cancellation regressions passed on Windows; do not infer Linux or detached-grandchild containment. |
| Resource coordination | Cooperative claims and stale-claim recovery tested; OS permissions and external writers remain outside the authority. |
| Durable execution | Jobs and workflows still use separate SQLite authorities. Cross-database atomic admission, fencing and external side effects remain unresolved. Never assume exactly-once execution after an uncertain dispatch. |
| Direct HTTP | Previously accepted non-loopback bind; now rejects nonnumeric and nonloopback hosts. Four regression cases reproduce the old defect. |
| Authentication | Optional locally provisioned bearer identities for direct IPv4 HTTP, owner/metadata observer roles, catalog and dispatch checks. Default unauthenticated loopback trusts local callers. No tenant isolation, tunnel identity propagation, or extension authorization in this mode. |
| Filesystem | Existing access checks, resource claims and hash guards are not an OS sandbox. Run under a least-privilege account. |
| Tool contracts | UIA listing returns items/count rather than an ok envelope; demonstration now handles that documented shape. API-wide normalization not attempted. |
| Retention | Repeated failure fixtures are retained (failed workflows can be recovered). 598 rows remained after cycle 137 of the earlier soak. This is a storage-growth concern, not proof of a memory leak. Establish a safe archival policy before claiming bounded retention. |

Focused Windows regressions: 75 passed for auth, soak, process ownership and profiles; 5 benchmark tests passed. Additional cancellation, lock, crash and comparison test run: 76 passed, 2 skipped. Full Windows regression at f423f20: 3107 passed, 41 skipped in 832.73 seconds. Subsequent targeted authorization and actual owner-process termination checks: 14 passed, 2 platform-specific skips. The hosted dcd20ec [clean MCPB matrix](https://github.com/dibbed/computerpilot-mcp/actions/runs/47854307481), [packaging](https://github.com/dibbed/computerpilot-mcp/actions/runs/47854307398) and [platform validation](https://github.com/dibbed/computerpilot-mcp/actions/runs/47854307436) succeeded. Linux 3.10/3.12 CI passed; check the [full exact-SHA matrix](https://github.com/dibbed/computerpilot-mcp/actions/runs/47854307435) for final Windows status. Independent security review remains pending.

## Committed-source benchmark rerun

The later run used clean dcd20ec81ed8909d374a05877bfe2f0629c65cb6, Windows 10/Python 3.12.8, full profile, native read batch disabled, extensions disabled, default four-job capacity, and three repetitions. Full per-run data:
[Windows runtime benchmark JSON](../benchmarks/evidence/2026-12-07-dcd20ec/windows-benchmark.json) and
[Filesystem comparison JSON](../benchmarks/evidence/2026-12-07-dcd20ec/filesystem-comparison.json).

| Metric | Clean source result |
| --- | ---: |
| Cold server startup median | 2.247 s |
| Warm server startup median | 422.9 ms |
| Catalog median | 442.1 ms |
| Ten-job batch median | 6.479 s |
| Ten-job batch peak sampled tree RSS | 537.4 MiB |
| Ten-job batch last-run throughput | 1.499 jobs/s |

The three ten-job runs all succeeded. The launcher validation samples include a much slower first dependency setup, so its median is not a clean-install time. Benchmark runs are not directly comparable to the prior dirty checkout: capacity and host load differed.

Equivalent 1 KiB stdio reads, same pinned reference package 1.0.0:

| Concurrency | ComputerPilot reads/s | Reference Filesystem reads/s |
| ---: | ---: | ---: |
| 1 | 311.4 | 693.0 |
| 4 | 436.6 | 1603.7 |
| 8 | 523.8 | 1782.6 |

Throughput is the median across three sessions. This is a narrow workload, not a feature or security comparison. Raw files contain generated-fixture metrics and platform/runtime information only; no personal paths or credentials.

## Earlier exploratory benchmarks

Windows Python 3.12.8; three repetitions. Raw candidate report: .agent_state/maturity-evidence/windows-benchmark.json. Candidate was dirty, and native batch was inherited enabled. These are exploratory measurements, not release gates.

| Metric | Observed |
| --- | ---: |
| Cold startup median | 2.86 s |
| Warm startup median | 451.9 ms |
| Catalog median | 426.8 ms |
| Ten-job batch median | 7.10 s |
| Ten-job peak sampled process-tree RSS | 940 MiB |

Reproduce using python -m scripts.perf_benchmark --profile quick --runs 3 --suite catalog --suite startup --suite output --suite jobs --include-jobs --output .agent_state/maturity-evidence/benchmark-new.json. Use an idle dedicated host and record environment/profile/native flags. The revised reporter preserves per-run details and source_dirty. The original report predates those fields.

### Equivalent MCP filesystem comparison

Same 1 KiB synthetic files, stdio transport, exact content assertion, five warmups, 32 reads per concurrency level, three alternating repetitions. Official @modelcontextprotocol/server-filesystem@1.0.0, Node 22.18.0. Version 2.4.2 requires Node >=24 and was not executed. This is a narrow read workload, not equivalent security or broad feature coverage.

| Concurrent requests | ComputerPilot requests/s | Filesystem MCP requests/s |
| ---: | ---: | ---: |
| 1 | 313.4 | 648.3 |
| 4 | 485.8 | 1258.2 |
| 8 | 490.7 | 1713.5 |

Raw report: .agent_state/maturity-evidence/filesystem-comparison.json. In a separate npm prefix install the exact package with --ignore-scripts --no-audit --no-fund, retain package-lock.json and use npm ci for reruns. Locate the package's declared executable entry point and run:

    python -m scripts.compare_filesystem --filesystem-entry ABSOLUTE_ENTRY_PATH --runs 3 --output .agent_state/maturity-evidence/comparison-new.json

No competitor browser, document, GUI or durable-job equivalence established. No claim of superiority.

## Linux WSL2 benchmark (clean 69bd5bc)

Ubuntu 22.04 WSL2, Python 3.10.12, four logical CPUs, 7944.5 MiB RAM. Three repetitions, quick profile, catalog/startup/output/jobs suites. Native acceleration is not required. The initial UV environment lacked pip, so launcher validation failed while the other nine cases completed. The complete rerun used verified UV 0.13.13, `uv venv --seed --python /usr/bin/python3` followed by `uv sync --locked --no-dev --inexact`. All ten benchmark cases completed. The launcher can refresh dependencies using pip, so this is not a claim that the entire launcher run remained locked.

| Metric | Median |
| --- | ---: |
| Catalog (142 tools) | 536.192 ms |
| Launcher validation | 1144.863 ms |
| Cold server startup | 1478.952 ms |
| Warm server startup | 432.718 ms |
| Inline output, 1 KiB | 16.411 ms |
| Inline output, 1 MiB | 18.214 ms |
| One job | 1196.395 ms |
| Ten jobs, capacity four | 4002.101 ms |

Peak sampled process-tree RSS for the ten-job batch was 479.844 MiB. All 30 jobs across the three ten-job repetitions succeeded. [Raw complete report](../benchmarks/evidence/2026-12-07-69bd5bc/linux-wsl2-benchmark.json). WSL2 is not a native bare-metal Linux performance baseline. Different host resources, Python versions, tool counts and source commits prevent a controlled Windows/Linux speed comparison.

## Tunnel identity acceptance (local)

The direct HTTP bearer-policy acceptance passed against a disposable full-profile server: no credentials were rejected, the owner obtained the catalog, and the limited observer obtained exactly server_health. The official upstream tunnel-client v0.0.22 Windows amd64 CLI release archive was verified against its published SHA-256 (20dc25781971fdb99e6fe60fcdd154f1f1b49f4159438f5f63bb0e5e685727b1). Its in-memory local dev proxy was then launched against the authenticated loopback endpoint. Readiness failed with `wait for tunnel-client poll: context deadline exceeded`. No tunneled identity matrix was completed; no hosted tunnel credentials were used, and production was not changed. Do not treat this as proof of the reason for readiness failure or a hosted authentication pass. Upstream discovery/forwarding behavior needs separate acceptance before offering independent Secure Tunnel identities. No unauthenticated exception was introduced.

## Soak and interruptions

Earlier clean source c600631: 1h milestone recorded at 3665.516s; last observed report 9928.86s, 137 cycles, 4110 workflow fixtures, 1096 successful jobs, 274 MCP restart checks. Last cycle had no leaked leases or orphan rows; peak sampled growth 5840896 bytes. No final completion footer and no 24h/72h evidence. Do not treat censored run as a 72h pass. It exercised runtime recreation and simulated stale leases, not every live network/desktop failure.

Run only from a clean committed source checkout with disposable root:

    python -m scripts.duration_soak --root ABSOLUTE_DISPOSABLE_ROOT --duration-sec 3600 --interval-sec 60

Use 86400 and 259200 seconds for longer gates; each requires actual elapsed time and completion evidence. Test real worker termination, tunnel interruption, process trees, external side-effect reconciliation and resource growth separately. Never kill production workers to test recovery. The actual-owner crash regression verifies the owner PID and creation time, kills that specific process (including when Windows Python has a redirector), waits for natural lease expiry and reconciles the synthetic fsynced effect without replay. Passed on Windows. The duration harness explicitly closes only its own verified synthetic failed workflows so the 50-row retention gate does not erase real resumable failure evidence. On 123743e, a subsequent interrupted run recorded 6 successful cycles (385.516 seconds, 180 workflow fixtures, 48 jobs, 12 runtime restarts), retained 50 workflows and 48 terminal jobs, and had no orphan rows or leaked leases in the recorded cycles. The process disappeared without a completion footer; the cause is unverified. It was not a one-hour, 24-hour or 72-hour pass. Journal schema 2 now supports explicit cumulative resume only at a complete verified cycle boundary; partial cycles fail closed. See [duration-soak.md](duration-soak.md). The new harness passed a real stop/resume experiment on 390223d, completing a 40-second target with 52.125 seconds of cumulative time across two sessions and three complete cycles. The raw report distinguishes that result from uninterrupted time.

## Installation verification matrix

| Environment | Result |
| --- | --- |
| Windows 10 / Python 3.12.8 fresh venv, baseline | Runtime dependencies installed, pip check, main.py --check (157 tools), stdio create/read/replace/process/delete passed |
| Windows/Linux Python 3.10/3.12 hosted baseline | All four CI jobs succeeded |
| Windows candidate | Focused regression tests only; no clean candidate package validation |
| Linux / Python 3.10.12 WSL2 fresh UV cache and extracted MCPB | 47 locked packages, nine-tool observer catalog, synthetic file read passed |
| Windows / Python 3.12.8 fresh UV cache and extracted MCPB | 48 locked packages, nine-tool observer catalog, synthetic file read passed |
| Windows/Linux dcd20ec 3.10/3.12 hosted MCPB matrix | All four clean install jobs succeeded |
| macOS | Unsupported; not tested |

Fresh source setup: create a venv, activate it, pip install -r requirements-runtime.txt, pip check, python main.py --check. Install optional Windows and browser dependencies according to installation.md. Browser/desktop tools require their own platform prerequisites. Do not reuse the production state directory for acceptance.

## Client and demonstration evidence

See [client integration](../client-integration.md) and [product demos](../examples/product-demo.md). All five demo domains passed on Windows after the demo launcher used the base interpreter to match the actual UI owner PID. Desktop evidence covers discovery only. Claude Code connected to an isolated local endpoint. Codex accepted and listed the configuration; tool execution not verified. Cursor was not available on PATH and was not tested.

## Registry readiness

See registry-readiness.md. A deterministic UV MCPB candidate builder and metadata generator are implemented. The f423f20 source bundle (829929 bytes, SHA-256 3bb71dfa0da3d06bb16306a222164bda70a2e2e50e49ba0a8bb0ab8e76bc6c0f) passed official MCPB and Registry JSON schema validation. Extracted on Windows, UV created a fresh environment and installed 48 locked packages; real observer stdio initialization exposed 9 tools, denied command/mutation by catalog, and successfully read the synthetic fixture. On Ubuntu 22.04 WSL2 / Python 3.10.12 the same bundle was extracted into a fresh Linux temporary directory, installed 47 locked packages using verified UV 0.13.13 and passed the same nine-tool observer stdio check. This verifies Linux runtime behavior, not a clean physical VM or every architecture. A reproducible clean-install probe and four-cell Windows/Linux CI matrix were added; publication, ownership verification and client-specific bundle acceptance remain separate gates. Existing release archives are not MCPB packages.

## Remaining release gates

Full candidate Windows/Linux CI; repeated clean installs and candidate packaging; independent security review; transactional authority design; tenant ownership and tunnel identity; real crash/side-effect/fault injection; completed 24/72h soaks; failed-history retention policy; performance regression thresholds under controlled load; comprehensive native desktop action acceptance beyond discovery; Codex end-to-end and Cursor acceptance; verified MCPB distribution and publisher validation. Do not claim security isolation or macOS capabilities.

## Follow-up local tunnel identity verification

The original readiness failure was reproduced with an authenticated endpoint, while the otherwise equivalent unauthenticated synthetic observer control became ready. In the official local Go proxy v0.0.22, configuring discovery-only headers with a limited synthetic probe credential and disabling OAuth discovery (not using a static runtime Authorization fallback) resolved the startup barrier. A subsequent clean bd22586 acceptance passed concurrent and repeated owner/observer/missing/invalid/duplicate credential requests and verified the owner synthetic mutation and observer denial before any effect. See [client integration](../client-integration.md#verified-local-tunnel-acceptance) and [raw matrix](../security/evidence/2026-12-07/tunnel-local-identity-matrix.json). This supersedes the earlier local-only readiness gap, not the hosted acceptance gate.
