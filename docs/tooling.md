# Tooling and Workflows

ComputerPilot MCP exposes typed MCP tools grouped into capability domains. The default `full` profile enables every domain supported by the current platform.

## Profiles

Available profiles:

- `minimal`
- `coding`
- `coding_core` (opt-in; model UX pilot pending)
- `read_batch` (explicit opt-in; seven fixed read/discovery tools)
- `git`
- `testing`
- `documents`
- `desktop`
- `browser`
- `operations`
- `full`

Set:

```text
MCP_TOOL_PROFILE=<profile>
```

`discover_tool_domains` reports the requested and active domains, platform capabilities, and native/external tool counts. To compare a cached catalog with the server, compare `tool_names_sha256` with SHA-256 of the sorted tool names from all `tools/list` pages joined by LF and encoded as UTF-8, without a trailing LF. A mismatch calls for a fresh listing on the same profile. Matching names can still have updated schemas or descriptions. Compare `extension_catalog_generation` within the same `runtime_generation` to detect a published extension change. `recommend_tools` searches only the tools actually visible in the active profile and attaches shared execution metadata when known.

`coding_core` uses the coding domains with an exact 44-tool native catalog covering discovery, files, project/LSP context, verification, Git, recovery and job observation/cancellation. Set it before startup and restart; clients can cache the catalog for the whole session. Choose `coding` or `full` and restart when broader capabilities are needed. Hidden native tools are rejected before dispatch, and extensions need explicit `coding_core` profile eligibility. Profiles are capability filters, not security sandboxes; visible mutations keep their existing policy, lifecycle and recovery guards. Static SDK journeys pass, but the separately budgeted live-model UX comparison is unverified; this profile does not change the default.

### Experimental native audio delivery probe

`test_audio_delivery` takes no arguments and returns a single integrity-checked, short synthetic WAV as MCP `AudioContent` with MIME `audio/wav`. It is available by default in the full profile; restricted allowlists are unchanged. No arbitrary audio file is read and no external model is called. SDK transport success does not establish that a client or model can perceive audio. Codex returned inaccessible audio in an isolated test; ChatGPT Web understanding is unverified. `read_file` remains a text reader with existing image delivery and binary-file rejection. General `read_media` is not part of this release.

### Opt-in native read batching

The [2026-10-28 real GPT/Tunnel acceptance](development/NATIVE-READ-BATCH-LIVE-ACCEPTANCE-2026-10-28.md) measured 5 warmups and 30 rounds per case through the connected plugin. N16 p95 was 9.895 seconds for the fastest direct mode (parallel 4) versus 1.646 seconds for Batch 4, an 83.37% reduction. N4 improved from 4.587 to 1.680 seconds. All 1,470 calls returned correct, complete results and the service drained its active read/claim counters. The operator installation keeps Batch enabled across normal starts; other installations still opt in. These are measured connection results, not a general latency guarantee.

The 2026-10-28 Windows follow-up reuses only immutable ctypes API declarations; every read still opens its own handles and performs the existing ancestor/reparse and source checks. With 5 warmups and 30 measured pairs, the production harness measured single-file paired p95 overhead of 4.5592 ms (memory), 4.6566 ms (stdio without concurrent validation load), and 4.6430 ms (local HTTP), below the unchanged 5 ms threshold. A stdio run overlapping static validation measured 7.7113 ms and is retained as a contention result. These local measurements do not establish GPT catalog availability or real Tunnel performance; the connected-plugin evidence is recorded separately above.

The opt-in `read_batch` profile contains only `read_file`, `native_read_batch` and five existing discovery, health and advisory route tools. Select `MCP_TOOL_PROFILE=read_batch` **before starting the server**, or retain the complete full catalog with `MCP_TOOL_PROFILE=full` and `MCP_NATIVE_READ_BATCH_ENABLED=1`. Reconnect/refresh clients that cache `tools/list`; local SDK discovery does not prove the GPT plugin has refreshed. The default full catalog and the `coding`, `coding_core` and `minimal` catalogs stay unchanged. Other profiles reject an enabled flag before registration. Profiles are tool filters, not OS security sandboxes. Use `read_file` for a single file. The recorded Windows local and real GPT/Tunnel acceptance passed; new hosts/configurations require their own operational verification. On Windows, use the [controlled opt-in activation procedure](troubleshooting.md#native-read-batch-activation-on-windows) rather than directly restarting an MCP-owned process.

`native_read_batch` accepts an explicit local `root` and 1–16 ordered, uniquely identified `read_file` windows. Each item has `path`, optional line window, offset, encoding and `max_chars` (default 4096, maximum 16384). `max_parallel` is 1–4 (default 1); cooperative `timeout_sec` is at most 60 seconds (default 10). The server accepts at most four simultaneous batches and four in-flight reads across them. Each regular file is limited to 2 MiB; aggregate source data to 8 MiB, requested result text to 64 KiB, and the encoded response to 192 KiB. Invalid request shapes are rejected before dispatch, while valid independent items can return separate errors.

Results preserve input order and report bounded per-item status, completeness, truncation, read hash and source size. **There is no atomic snapshot across files**. Detected source changes, symlink or network paths, unavailable/hidden tools and resource exhaustion fail closed. Cancellation/deadline stops admission of new work and suppresses late success, but cannot forcibly interrupt a blocking OS file read; resource slots remain occupied until actual completion. Profile eligibility is checked after both read-slot and durable-claim admission. Shutdown seals new admission; the claim connection closes after actual reads drain, and a restarted reader has a separate lifetime. This tool does not execute commands, write files, accept arbitrary tool names or wrap Git/search. An SDK client may issue one `native_read_batch` call instead of multiple `read_file` calls for independent local windows; a fixed-profile client without catalog refresh must reconnect after profile changes. **Do not assume a local speedup:** the 2026-10-27 Windows production-dispatcher in-process SDK run (30 measured pairs, 5 warmups) measured four direct reads at p50 4.415 ms versus batch parallelism 4 at 12.949 ms, and 16 direct reads at 16.610 ms versus batch at 46.961 ms. Batch reduces the number of requests from N to 1, so it can save time across sufficiently high-latency transport hops, but live Tunnel and model end-to-end latency have not been measured.

Each read opens files relative to the admitted directory on POSIX. On Windows, parent handles prevent directory replacement during the read and reparse-point files are rejected. A conflicting rename or delete can therefore fail until the read finishes. These checks do not make the server an OS sandbox.

For an isolated comparison of the actual batch tool with sequential reads, client-parallel reads (caps 2/4), Batch (caps 1/2/4) and (in-memory only) available PowerShell, run `python -m scripts.perf_benchmark --suite native_batch_production --runs 30 --output native-batch-production.json`. Add `--native-batch-transport stdio` or `--native-batch-transport http` for an owned full-profile subprocess; the default is in-memory. The HTTP fixture binds loopback on an OS-assigned port, requires an ephemeral bearer credential and checks unauthenticated rejection. Subprocess fixtures advertise full opt-in schemas but restrict dispatch to the two file readers and health; no operator credentials or live state are forwarded. No transport uses the live Tunnel or operational databases. `--native-batch-rtt-ms 100` adds independent per-call simulated delay and labels the report `SIMULATED`; it is not a Tunnel measurement. The older `native_batch` suite still measures a private prototype. Reported wire bytes cover encoded MCP messages, excluding HTTP headers/TCP/TLS. Single-file acceptance uses the nearest-rank p95 of matching per-round Batch-minus-direct samples, not a difference of separate percentiles. Production mode, thirty measured rounds and zero simulated delay are required for acceptance eligibility; the private prototype never qualifies. The legacy theoretical wait-saving field uses independent call waves (ceil(N/cap) for client-parallel calls) and excludes execution time. p99 remains exploratory. Subprocess server peak reads/CPU/RSS and native process-tree exit are reported separately from client measurements. Standalone transports terminate their owned server only after calls drain; this does not demonstrate live plugin refresh or graceful production restart.

Historical pre-optimization result (superseded by the 2026-10-28 local and live acceptance above): With the owned claim connection, direct versus batch parallelism 1 measured p50 1.337/5.632 ms (difference 4.295 ms), but p95 1.631/8.123 ms (difference 6.492 ms). A passing median does not establish the tail-latency gate. All 20 cases had zero errors and equivalent output hashes; batch/read/claim counters drained and the connection closed. The measured production-source manifest is `418fe7aad95e9088e0e83b0a31b95481132bdba9ca57166978b3bbc1f162753f`; raw report SHA-256 is `55bf7bbf57f852ccda793f4ee69ac77b6bac3ad86a2567bba69abb1fc22cfdc3`. Normal stores retain separate connections; the batch store serializes SQL leases on its existing lock, rolls back abandoned transactions and keeps FULL durability. These checks remain required; synthetic hop savings do not waive acceptance. Prefer `read_file` for a single file.

## Adaptive execution routing

Use the routing diagnostics when an agent or workflow needs to decide *how* an intent should be executed without executing it yet:

- `execution_candidates`: returns a bounded set of valid and rejected candidate routes with capability checks and machine-readable rejection reasons;
- `execution_recommend`: returns one deterministic, explainable recommendation plus bounded candidate details when explanation is enabled.

Supported initial structured intents are:

`filesystem.read`, `filesystem.write`, `filesystem.edit_batch`, `filesystem.patch`, `code.rename`, `git.read`, `git.write`, `process.run`, `process.powershell`, `process.durable`, `system.inspect`, `document.excel.read`, `document.excel.write`, `document.docx.read`, `document.docx.write`, `document.pdf.read`, `document.pdf.create`, `browser.interact`, `desktop.semantic.interact`, and `desktop.raw.interact`.

Use native file/search/Git tools for their structured operations, `process.run` for an executable, and `process.powershell` for cmdlets or pipelines. The PowerShell intent requires the PowerShell capability and has no executable fallback. Existing cost/latency tiers are ordinal planning estimates informed by the local execution-cost benchmark; they do not measure network or model latency. Recommendations never dispatch a tool or grant permission.

For known independent edits, `filesystem.edit_batch` recommends `safe_refactor` within one file and `filesystem.patch` recommends the guarded multi-file `apply_patch`. Edits depending on earlier results need separate calls. These intents do not merge requests or change backup, hash, rollback or recovery rules. `process.durable` recommends `submit_job` for work that must survive a client disconnect; collect progress with `job_wait`. Keep short commands and bounded stdin on `process.run`, which does not provide an interactive terminal session.

The planning client maps a request such as "write cells in Excel" to a canonical intent before calling `execution_recommend`:

```json
{"intent":"document.excel.write","allow_raw_desktop":false}
```

When available in the active profile, this recommends `native.excel` and `excel_write_range`; the client then calls that typed tool with its validated arguments. The recommendation performs no write and grants no execution permission. Free-form requests are not canonical intents: an unsupported intent returns `unknown_execution_intent` with the existing supported-name hint. Profile choice is described in the [profile guide](../README.md#tool-profiles).

The initial route classes are `native.filesystem`, `native.code`, `native.git`, `native.process`, `native.system`, `native.excel`, `native.docx`, `native.pdf`, `semantic.browser`, `semantic.windows_uia`, reserved `visual.desktop`, and `raw.desktop`.

`deterministic-v1` is rule/metadata based; it does not use an opaque model score. Exact structured routes are preferred over semantic UI routes and raw coordinates when all are valid. Unsupported profile/platform routes are removed before ranking.

Hard safety rules include:

- raw desktop must be explicitly permitted and cannot be auto-selected for destructive work;
- stale semantic references cannot fall back to coordinates;
- destructive ambiguous semantic targets fail closed;
- macro-preservation requirements exclude routes that cannot prove fidelity;
- `visual.desktop` is unavailable in v0.9.

There is intentionally no `execution_run` tool in v0.9. The selected route still resolves to existing typed tools and their existing validation, lifecycle, audit, recovery, and permission behavior.

## Filesystem and editing

Use the smallest mutation primitive that matches the task:

- `read_file` for bounded reads;
- `replace_exact` for a known fragment with an expected match count;
- anchored replacement for a uniquely bounded region;
- function/class replacement for Python symbol bodies;
- `apply_patch` for transactional multi-file unified diffs;
- `safe_refactor` when validation and rollback should be coupled to edits;
- `write_file` only for an intentional whole-file replacement.

Filesystem read-modify-write paths use scoped resource locking. Where external editors may race the MCP, use SHA-256 preconditions on supported operations.

## Code intelligence

Project tools provide:

- project summaries;
- Python function/class/import lookup;
- dependency graphs;
- consolidated `code_context`;
- version-aware cached Python metadata.

Recursive project discovery skips generated child directories `.worktrees`, `.playwright-cli`, `.pytest-tmp`, and `.pytest-tmp-*`, alongside the established exclusions. Explicitly targeting an excluded directory or file still allows inspection. `project_summary.files_scanned` describes the filtered scan; `top_level` remains a bounded raw inventory and may include excluded names. Raw filesystem listing retains its own behavior. An explicitly changed Python file that exists outside the scanned index makes `affected_tests` report `changed_python_outside_scan`, `complete=false`, and a full-suite fallback; it is not silently dropped.

Language tools add LSP-based:

- definition;
- references;
- document/workspace symbols;
- hover;
- call hierarchy;
- diagnostics;
- transactional rename;
- code-action workspace edits.

The default language layer uses a trusted discovered `pyright-langserver --stdio` executable and bounds one-shot protocol requests. The pip launcher resolves Node through `PATH`; the provider environment adds only the discovered Node directory and does not inherit the rest of the parent environment. Real Pyright acceptance passed on Linux and Windows; macOS real-provider execution remains unverified. Opt-in persistent sessions require reviewed local configuration through `MCP_LSP_PROVIDERS_CONFIG` and `MCP_LSP_PERSISTENT_ENABLED=true`. The configuration accepts at most six explicit provider identities: `pyright`, `typescript`, `phpactor`, `intelephense`, `html`, and `css`; executable and entrypoint SHA-256 pins and trusted workspace roots are checked before launch. Configuring two providers for the same language and root is ambiguous and fails before dispatch.

For large Python workspaces, Pyright's source inventory must exclude
disposable generated directories independently of Git ignores. This
repository's `pyrightconfig.json` covers every tracked first-party Python
source root while excluding `output/`, `graphify-out/` and `.worktrees/`.
The persistent LSP budget is now 768 MiB per session and 3 GiB total,
with at most six concurrent sessions, 180-second idle retirement and
per-document, handle and cache admission limits. HTML and CSS have
opt-in, pinned Node providers (also routing SCSS/LESS through CSS).
The HTML/CSS real-provider smoke verified Symbols and Push Diagnostics,
not every advanced language service. See
`development/LSP-FIVE-LANGUAGE-ARCHITECTURE.md`.

For native Windows PHP, `intelephense` uses a pinned Node executable plus its pinned `lib/intelephense.js` entrypoint with `--stdio`; PHPActor remains available for supported operator-selected runtimes. [Intelephense](https://intelephense.net/docs) provides definition, references and push diagnostics without a premium licence. Sessions isolate its caches and licence lookup under their private runtime directory, and remove that directory after confirmed process cleanup. Premium operations, including rename and code actions, are outside this free-provider acceptance; no licence is loaded or activated. Provider configuration is never enabled automatically. See [real-provider acceptance](development/REAL-LSP-PROVIDER-ACCEPTANCE-2026-10-26.md) for tested versions, reproduction and limitations.

## Git

Read operations include:

- status;
- bounded diff/show;
- blame;
- merge base;
- changed files;
- branches;
- conflicts.

Guarded mutation operations can:

- create a branch;
- stage explicit paths;
- commit the current index;
- restore explicit paths from an explicit revision.

The MCP Git surface intentionally does not expose force-push, reset, clean, or arbitrary push operations.

## Testing and diagnostics

Testing tools integrate:

- pytest;
- Ruff;
- mypy;
- affected-test selection;
- merged diagnostics;
- change-aware verification;
- durable validation watches.

`affected_tests` keeps Python selection by default and accepts `test_backend="auto"` for read-only package runner plans.
JavaScript, TypeScript, PHP and other executable or unclassified changes always report unknown coverage, including in the
default Python mode. Auto mode uses bounded package/runner metadata and source fingerprints; it recommends package full
suites and broadens across packages when dependency coverage is unavailable. It never starts an LSP provider or executes
package scripts/configuration. `package_selections`, `missing_inputs`, `source_fingerprint`, Git/worktree identity and
`total_exact` describe the evidence and its limits. Renames preserve destination-only `changed_paths` and expose both
paths through `touched_paths`; deleted tests are not suggested as runnable files. The result cap applies across flat
Python tests and package selections. A full-suite recommendation or `tests=[]` with incomplete evidence is not test success.
Verification entrypoints keep Python selection by default and accept opt-in `test_backend="auto"` to add the selected package runners after the Python pytest scope. Auto mode validates the plan and every runner identity before dispatch, never installs dependencies or runs package scripts, and reports unknown coverage when a required runner is unavailable or the plan is incomplete.

Internal runner helpers bind the current workspace, installed entrypoint and host runtime to hashes, then revalidate
them under managed package claims before each direct invocation. They use fixed argv for Jest 29, Vitest 3,
PHPUnit 11 and Pest 3; unsupported versions remain unavailable. Python keeps its virtual-environment invocation path,
and unittest requires an explicit selection. Package scripts, shell launchers and automatic installs are excluded.
Reports use private temporary storage and bounded parsing; missing, invalid or zero-test results remain unknown.
Package runners receive a private temporary home directory through `HOME` and `USERPROFILE`; credential and loader variables remain scrubbed. Project discovery excludes Composer `vendor` dependencies alongside `node_modules`; explicitly selected installed runner metadata is still validated.
Timeouts use the existing owned process-tree cleanup and never retry a possibly completed run. These helpers do not
establish sandbox isolation or prove that an installed foreign runner has passed its real integration gate.

Recommended code-change loop:

```text
code_context
    ↓
apply_patch / rename_symbol / replace_exact
    ↓
affected_tests
    ↓
verify_changes
```

`verify_changes` can run syntax, Ruff, mypy, and the narrowest sound pytest scope. Shared/repository-wide changes can fall back to the full suite. Omitted `test_backend` remains `"python"`; opt-in `test_backend="auto"` also dispatches the selected package runners under the same resource claims, shared analyzer capacity, and deadlines. A required runner that is unavailable or a package plan that cannot be completed makes the result unknown rather than passed. Foreground verification stays serial by default with `max_parallel_checks=1`. Read-only analyzer work can opt into capacity 2–3 only with `fail_fast=false` and `ruff_fix=false`; incompatible combinations are rejected before planning or analyzer dispatch. Parallel foreground verification is synchronous and non-durable, so client disconnects do not turn it into a background job. `stage_timeout_sec` remains a per-stage ceiling while `total_timeout_sec` bounds the verification run but is not a hard thread-kill deadline, and participating analyzer invocations also consume the shared MCP_MAX_RUNNING_ANALYZERS budget; unrelated external processes remain outside that cooperative limit.

`collect_diagnostics` also stays serial by default. Set `max_parallel_checks` to 2 or 3 to run independent Ruff, mypy, and pytest backends concurrently while preserving request-order stages and the existing deterministic merged diagnostic ordering. `timeout_sec` remains a per-backend ceiling. Optional `total_timeout_sec` (up to 10800 seconds) includes queue time and clamps each backend's effective timeout; a backend that has not started before the total deadline is reported timed out and `required_unknown=true`. Backend exceptions are isolated as unavailable stages so successful sibling diagnostics are retained. Thread cleanup can outlive the exact deadline while an already-running owned analyzer is terminating, so the total deadline is a scheduling/result bound rather than a promise to kill Python threads at that instant.

For long checks, `start_verification` accepts the verification inputs plus a required `idempotency_key`, optional
`queue_timeout_sec`, and `max_parallel_checks` (1–3, default 1). The inputs include `test_backend`; omitted or previously
stored requests without it continue to run Python verification. It is available when both testing and jobs domains are
active, including `coding` and `full`; existing profiles and foreground response contracts are unchanged.

Start the job, retain its ID, and continue independent work. Collect `job_wait`/`job_output` when the result is needed.
`accepted=true` means submission succeeded. Require job status `succeeded`, exit code zero, and a final JSONL `result`
with `ok=true`, `required_unknown=false`, and `freshness=current` before a dependent decision. Keep partial JSONL lines
between progress chunks. Missing or incomplete final records are unknown, even if output was received.

Output uses schema version 1 events: `started`, `stage_started`, `stage_finished`, `result`. Each record is bounded to
64 KiB, the controlled stream to 4 MiB, and diagnostics explicitly report truncation. The worker runs under ComputerPilot's
interpreter; analyzers select the target project's interpreter. Test caches and temporary directories are isolated per run.

Input snapshots hash a conservative tree excluding standard dependency/runtime/cache directories, bounded to 10,000 files,
64 MiB and 10 seconds per snapshot. Explicit changed files are included even inside an excluded directory; missing explicit paths are also bound so creating them invalidates the snapshot. The same limits apply to these inputs. Inaccessible inputs, symlinks, changing files and exhausted bounds fail closed. Auto verification also records bounded runner identities separately from the repository snapshot; the worker revalidates those pins and the input fingerprint before dispatch, and a changed manifest, runner configuration or entrypoint rejects the run as stale instead of replaying it.
Requests are limited to 64 KiB and the native Windows command-line limit. Use a new idempotency key after changing the
request or input revision. Deduplication lasts only as long as the existing job record is retained.

Do not edit tested inputs while their job runs. Changes before or during execution invalidate the result; unrelated input
changes may conservatively do so too. Start/end hashes cannot detect a transient change that is reverted during a run.
Use `cancel_job` to cancel the owned process tree. Disconnecting a client does not cancel a durable job.
If ownership cleanup cannot be confirmed, the job reports failure with a bounded cleanup error instead of successful cancellation.

For opt-in parallel checks, set `max_parallel_checks=2` or `3` and `fail_fast=false`, with `ruff_fix=false`.
Syntax is a preflight; Ruff checks, mypy and pytest may then overlap, with deterministic result ordering and one total
deadline. Background verification rejects `ruff_fix=true`; fix source with the foreground tool first, then submit verification. Fail-fast remains serial only. A syntax stage skipped because there are no Python targets does not suppress full-suite analyzers. Four active jobs with three checks each can run up to twelve analyzers;
the job limit is not a limit on all descendant processes or threads.

## Terminal and processes

Choose execution based on intent:

- `run_process`: bounded foreground executable without implicit shell expansion.
- `run_background`: long-running process owned by the current runtime session. The public tool uses the same workspace/declared/exclusive resource contract as foreground commands and retains its claims until owned process-tree cleanup. `admission_timeout_sec` bounds resource waiting, not service lifetime. It is not durable or idempotent; use `submit_job` for retry-safe reconnect/recovery. Inherited capabilities cannot launch session background processes that outlive their parent.
- `submit_job`: durable execution that should survive MCP runtime restarts. Default `execution_mode="auto"` scopes the job to its working-directory subtree or its supplied resource claims. Independent workspaces can run concurrently; overlapping workspace writes wait. For parallel jobs in one workspace, declare disjoint resources; for unknown or host-wide effects use `execution_mode="exclusive"`. Claims are a trusted-caller contract, not OS isolation.
- `run_cmd`: intentional Windows CMD expansion.
- `run_shell`: intentional POSIX shell expansion on Linux/macOS.
- PowerShell execution: available where PowerShell/pwsh exists.
- `windows_scheduled_task`: read the state and last result of one existing local task using its exact absolute task path, for example `\Folder\TaskName`. This uses Task Scheduler's local API and does not acquire the exclusive terminal command claim.

For a foreground command whose reply might be lost, supply a fresh, unpredictable `operation_id` before dispatch. `command_status` can recover its state, exit code, process timeout flag and admission error in the same runtime. Completed entries are retained for up to five minutes, subject to the registry limit. Keep the ID private because it also authorizes `cancel_operation`. Use durable jobs when you need to recover stdout/stderr or check the result after a runtime restart.

Launch temporary services such as a test PostgreSQL instance directly in foreground mode with `run_background`, then use `process_output` to check readiness. The launched root must stay running for the service to remain owned. Foreground commands reap their process tree when the command ends. For a service that must outlive ComputerPilot, use the system service manager.

Direct terminal commands default to `access="auto"`: a cwd-subtree write claim, or supplied resource claims. Independent workspaces can overlap with durable jobs. Use `access="declared"` with 1–32 explicit filesystem resource claims (path, mode, scope) for disjoint work in one workspace; an exact read claim protects the working directory itself, so a writer of the whole subtree still conflicts; declare all actual shared paths, including external caches or Git metadata. Use `access="exclusive"` for unknown or host-wide effects. Legacy `access="read"` still takes an exclusive claim. Resource declarations are cooperative, not OS isolation. If admission times out, the command did not start. The error includes the blocker observed at the last admission check. `server_health.resource_admission` shows current counts and bounded samples of the oldest requests, using operation categories and request ages. Use typed native tools for scoped reads and durable jobs for commands that need time in the queue.

## Durable jobs

Typical flow:

```text
submit_job
    ↓
job_status / job_wait
    ↓
job_output
    ↓
cancel_job when needed
```

Durable jobs use persistent state, independent workers, bounded admission control, idempotency keys, status versions, and disk-backed output.

Keep the idempotency key and submitted arguments until you know the outcome. After a lost response, retry the same submission with the same key to recover the original job ID, then use `job_wait` and its output cursors. Wait for the final state and exit code before acting on the result. The standard launchers default to eight running durable jobs and four shared managed analyzers (direct Python fallback: four and three, respectively). `MCP_MAX_RUNNING_JOBS` accepts 1–256 and `MCP_MAX_RUNNING_ANALYZERS` accepts 1–64; these are capacity ceilings, not recommended host loads. Restart all sharing processes together to apply budget changes. Independent jobs and workspace-scoped or explicitly declared foreground commands can overlap; explicitly exclusive jobs and commands retain their host-wide coordination contract. Known conflicts with durable jobs, verified live native holders or pending contenders, and currently leased workflow holders or pending contenders stay queued without reserving a worker. The oldest known blocked scoped job gets advisory priority over newer competing resource claims while unrelated work can pass. Inherited-capability jobs and host-exclusive waiters do not create an additional priority fence. External admission races can still consume a slot until admission, cancellation or expiry. `queue_timeout_sec` covers resource admission and ownership preflight through the final pre-dispatch boundary; `timeout_sec` governs execution independently, starting before spawn. The shared process wait treats completion first observed after the deadline as timed out, even if its exit code is zero. Terminal deadlines include admission and execution; cleanup may take additional time. No-effect admission expiry/cancellation releases resources instead of quarantining them. Unverifiable active process identities retain capacity until positively resolved. Foreground commands and background start/admission use a separate worker-thread limiter from default SDK work. After owned tree cleanup, identity-verified dead child analyzer permits linked to an active parent can be reclaimed; quarantined parents remain an explicit reconciliation boundary.

Do not place secrets in `idempotency_key` values.

### Long-running verification and continuation observations

A long **workflow** can last many minutes, but each direct MCP `tools/call`
still has its own caller/Tunnel response deadline. A larger local
`timeout_sec` or `job_wait` heartbeat does **not** extend that deadline.
For a potentially expensive suite, prefer the durable workflow below instead of a long direct `run_pytest`, `verify_changes`, or `collect_diagnostics` call:

```text
start_verification (or submit_job with a stable idempotency_key)
    -> job_status / short job_wait / jobs_snapshot
    -> job_output (bounded byte cursors)
    -> inspect terminal status, exit_code and verification result
```

`submit_job.ok=true` means **accepted**, not tests passed. A job may return
`failed` with `exit_code=1`; preserve that result. If ChatGPT stops making
MCP requests, the durable job can finish without any further model polling.
When a new user turn arrives, first use `list_jobs`, `job_status`,
`jobs_snapshot` and `job_output` to recover the **existing** job.
Do not re-submit a possibly executed side effect with a new idempotency key.

Queued jobs expose `queue_phase` (`awaiting_worker` or `waiting_resources`)
and `queue_wait_seconds`. Shell/CMD/PowerShell execution defaults to workspace-scoped
admission; explicit `exclusive` and legacy `read` retain host-wide coordination. A `resource_admission_timeout` means
the command **was not dispatched**. Prefer `read_file`, `native_read_batch`
and typed Git/status tools for safe observation alongside long jobs.

The Supervisor's `transport_health.continuation` and rotated
`transport-health.jsonl` report only a **local observation**:
`LOCAL_CALL_ACTIVE`, `JOB_ACTIVE`, `JOB_WAITING_RESOURCES`,
`JOB_FINISHED_NO_NEXT_POLL_OBSERVED`,
`UPSTREAM_IDLE_AFTER_ACCEPTED_RESPONSE`, `TRANSPORT_RESPONSE_UNCERTAIN`,
or `UNKNOWN`. Timestamps and the `correlation="temporal_only"` label
make clear that the most recently updated local job is **not necessarily**
the job associated with a particular hosted ChatGPT turn.
An HTTP 200 accepted by Tunnel does **not** prove ChatGPT consumed the
result. No local diagnostic can force ChatGPT to continue, and upstream
idle alone never authorizes an automatic Tunnel restart or command replay.

## Recovery

Standalone mutation recovery tools support:

```text
list_uncertain_operations
    ↓
inspect_uncertain_operation
    ↓
reconcile_operation
```

If persisted evidence cannot decide the result, an operator can explicitly acknowledge it.

The recovery layer does not automatically replay arbitrary uncertain side effects.

## Durable workflows

Workflows provide persisted multi-step orchestration with version guards, leases, retries, cancellation, operation checkpoints, and reconciliation.

Typical flow:

```text
workflow_plan
    ↓
workflow_start
    ↓
workflow_execute
    ↓
workflow_status / workflow_operations
```

If an operation becomes uncertain, reconcile it before resuming. A step may also declare a bounded `execution_intent`; the workflow store persists the selected route/policy/decision before execution and preserves bounded fallback history. Uncertain operations are not rerouted or replayed by the router.

Custom workflows can opt into `execution_mode="dag"`. Every DAG step requires a case-sensitive `step_id` of 1–100 ASCII letters/digits/`_`/`-`; `depends_on` contains step IDs, permits explicit roots with an empty list, and rejects duplicate, self, unknown and cyclic dependencies before persistence. `max_parallel_steps` is bounded to 1–16 and `total_timeout_sec` to 1–86400 seconds; DAG omission normalizes the total deadline to 7200 seconds, while sequential workflows retain cap 1 and no new total deadline. Status preserves original step order and adds derived `depends_on`/`readiness`, stable topological order, requested/effective parallel caps, ready/active/blocked projections, and active admission count. Internally the scheduler claims only dependency-ready operations in stable index order, atomically reserves workflow execution capacity, active resource claims and the bound `attempt_token` in one SQLite transaction, and crosses an explicit durable `may_dispatch` barrier before calling an action. Resource-blocked requests retain pending tickets without consuming execution capacity. Capacity-denied operations do not activate or create a claim. This atomic workflow admission does not combine the separate durable jobs database with the resource database. Schema 9 additionally persists fair all-or-none resource requests with read/write exact/subtree claims and shared runtime-capacity requests. Workflow actions derive conservative footprints: repository verification is write-coarse because pytest can execute repository code, arbitrary durable commands take an exclusive managed-host coordination claim plus their working-tree subtree, and Git mutation footprints include the actual Git common-dir so linked worktrees conflict correctly. Participating direct patch/Git/terminal/job boundaries use the same claim authority; external programs do not. Active claims are quarantined on workflow lease loss and must be explicitly reconciled before conflicting work can proceed. Foreground verification, background verification workers, diagnostics and workflow verification share the configured analyzer capacity instead of multiplying their local concurrency caps. Late results cannot settle an operation after their attempt loses version/token ownership. The public MCP/worker path reads the default-off MCP_WORKFLOW_DAG_ENABLED operator setting. Plan/start/status and dry-run work while disabled, and execute refuses before lease acquisition. After same-version recovery, ownership, review and platform gates pass, enable the setting and restart the server/workers; begin with max_parallel_steps=2 on an approved fixture. Turning it off stops new DAG execution after restart and preserves pending/uncertain evidence; drain or cancel active work first. See configuration.md for shared budgets and rollback constraints.

Nested managed commands reuse only an active, matching internal owner capability within the parent's resource scope. The runtime propagates this private context to owned child processes and analyzer threads; the reserved environment value cannot be replaced through a tool's `env` argument. DAG `verify_changes` with `ruff_fix=true` is rejected before workflow persistence with `workflow_parallel_fix_unavailable`; sequential workflows and foreground serial fix behavior remain supported.

Built-in plans:

- `implement_and_verify`
- `safe_git_commit`
- `prepare_release`

`deploy_and_healthcheck` requires an explicit project adapter and otherwise fails closed.

## Native documents

The portable `documents` profile/domain provides structured file-native operations without launching Office applications.

Excel:
- `excel_inspect` and `excel_list_sheets` for workbook/sheet metadata;
- `excel_read_range`, `excel_find`, `excel_get_formula`, and `excel_table_info` for bounded reads;
- `excel_write_range`, `excel_clear_range`, sheet add/rename/delete, formula assignment, and table creation for guarded mutations.

Excel mutations accept optional SHA-256 preconditions and use staged validation, backup, and atomic publication. `.xlsm` mutations preserve the VBA project only when the staged archive contains byte-identical VBA content. A macro-bearing `.xlsx` is rejected. Workbook ZIP structure and expansion are bounded before OpenPyXL parsing.

DOCX:
- `docx_inspect`, `docx_read`, and `docx_find`;
- `docx_replace_text`, `docx_insert_paragraph`, `docx_replace_table_cell`, and `docx_create`.

DOCX mutation is deliberately conservative. `.docm`, comments, tracked changes, headers/footers, arbitrary WordprocessingML mutation, and replacements that span differently formatted runs fail closed rather than guessing a formatting result. DOCX archives are validated for traversal, duplicate members, encryption, CRC failure, expansion, and required package members.

PDF:
- `pdf_inspect` and `pdf_metadata`;
- `pdf_page_text` and `pdf_extract_text` with explicit page/character bounds and optional file-backed delivery;
- `pdf_create_from_text` and `pdf_create_from_markdown` for deterministic new PDFs.

Encrypted PDFs expose encryption state but are rejected for text extraction. PDF creation supports A4/Letter, built-in PDF fonts, and a documented Markdown subset; it is not an arbitrary editor for existing PDFs.

All document mutations use per-target process/inter-process locking. Same-file writes serialize while unrelated document paths can proceed independently. Before atomic publication, the expected final SHA-256 is durably checkpointed into operation recovery so a crash after replacement can be reconciled without blind replay.

## Browser

Optional Playwright tools provide both legacy selector actions and a structure-first semantic browser surface:

- `browser_open_page` for session navigation/reuse;
- `browser_snapshot` for bounded semantic page structure with generation-scoped node refs;
- `browser_query` for targeted role/name/label/text/test-id lookup without returning the full tree;
- `browser_click_semantic`, `browser_fill_semantic`, and `browser_select` for semantic mutations;
- `browser_wait_for` for bounded state, URL, text, generation, and download waits instead of fixed sleeps;
- `browser_extract` for bounded text, links, tables, form fields, or a selected subtree;
- `browser_tabs` for explicit list/activate/close behavior;
- `browser_upload` for explicit local-file attachment;
- `browser_download` for controlled, sanitized, byte-limited downloads;
- selector-based click/fill and screenshots for compatibility and fallback;
- close.

Semantic refs are valid only for the snapshot generation that produced them. Navigation, semantic mutations, and tab changes invalidate previous refs. Ambiguous semantic mutation targets fail closed unless the caller explicitly selects a match.

Sessions use isolated browser contexts. Compatible sessions can share a browser process while remaining isolated at the context level. Semantic snapshot/action counters and download bytes are exposed through runtime health.

## Windows desktop

On supported Windows hosts:

- `desktop_screenshot`;
- active-window metadata;
- mouse click;
- Unicode keyboard typing;
- hotkeys;
- semantic UI Automation discovery/invoke/value/select/wait.

Prefer semantic UI Automation over screen coordinates when an application exposes a stable accessibility tree.

## Memory

Project memory stores compact versioned facts with provenance and optimistic revision checks.

It is intended for bounded project context such as architecture decisions, important paths, user preferences, and previous fixes. It is not a raw transcript store and does not override runtime safety/policy decisions.

## Local operations console

The loopback Control Panel at `http://127.0.0.1:8766/` is the operator-facing view of Supervisor/runtime state.

Use it to inspect:

- incident-first runtime and Secure Tunnel health;
- resource/storage budgets and performance summaries;
- Recent Jobs, including status, command/cwd metadata, bounded stdout/stderr, and guarded cancellation;
- Recent Operations, including search, outcome filters, paging, target inspection, and safe audit metadata;
- transport history, workflow/recovery state, execution-routing distribution/recent decisions, tool activity, Doctor checks, and redacted diagnostics export.

Detailed panel endpoints are control-token guarded. The panel is intended for loopback use, not direct untrusted-network exposure.

## Health and discovery

Ten native tools publish validated output schemas: `code_context`, `affected_tests`, `search_files`, `project_summary`, `job_status`, `workflow_status`, `server_health`, `verify_changes`, `language_diagnostics`, and `execution_recommend`. Their existing dictionaries remain the wire format; no extra SDK `result` wrapper is added. The other tools retain their current contracts.

These generated native output schemas omit descriptive annotations and redundant string-literal types, and collapse simple nullable unions only when their constraints still apply correctly. Literal data, property names, local `$defs`/`$ref` identities, validation ranges and conditional non-null requirements are preserved. Compaction does not change native inputs, tool names, descriptions, annotations, other discovery metadata, runtime validation, payloads or absent-versus-null behavior. A shared tool advertises the same output schema in every profile. The default native tool counts on Windows are `full=157`, `coding=101` and `coding_core=44`.

The Windows catalog test preserves the frozen P08 metadata fingerprint and bounds schema growth to 34,623 UTF-8 JSON bytes after excluding newly added descriptors (`full=161424`, `coding=100462`, `coding_core=47156` historical bytes). Descriptor budgets are 1,024 bytes each for `command_status` and `windows_scheduled_task`, 3,072 bytes for `submit_jobs`, and 2,048 bytes for `jobs_snapshot`, when the active profile exposes them. Serialization uses `ensure_ascii=False`, sorted keys and compact separators. The original P08 validation measured token growth with tiktoken 0.7.0 and hash-verified vocabularies. Those measurements cover encoded catalog data. The catalog benchmark also reports `output_schema_json_bytes`, the sum of compact UTF-8 JSON sizes of the output schemas.

An unsuccessful verification is a valid report with stages and explicit unknown outcomes. A recommendation with no eligible route remains an advisory result and grants no permission. Workflow status retains its existing state/checkpoint shape, including uncertainty. Health supports full snapshots, bounded summaries, and the compact unavailable response. Language diagnostics retain full versus unchanged pull reports, UTF-16 ranges, and any explicit completeness flag; opaque diagnostic data is redacted before validation. Unsupported stored job/workflow states return `output_version_unsupported`; malformed output returns a fixed `output_contract_violation` without echoing its payload.

`server_health` reports runtime/platform capability state plus resource/job/browser/workflow/recovery summaries and a bounded in-memory `execution_router` snapshot with policy, route distribution, fallback/no-route/rejection counts, native/semantic/raw usage, latency, and recent decisions.

Extension rows distinguish lifecycle errors (`last_error_code`) from the last error in the bounded call window (`last_call_error_code`). Provider features such as repository watchers have their own status tools. Browser capability reports the Python package; check the browser runtime with Doctor's `--browser` probe. When catalog counts differ, compare the active profile and catalog generation, then refresh the client catalog if the client caches tools across connections.

## External MCP extensions (v0.8)

When enabled, configured external MCP tools are registered directly on the server surface alongside native tools:

- **Naming convention**: Tools use the namespaced pattern `external.<extension_id>.<remote_tool_name>` (e.g., `external.fixture.read_value`).
- **Profile eligibility**: External tools must belong to the active profile (`MCP_TOOL_PROFILE`). In `minimal`, only approved read-only external tools are allowed. In `full`, tools require explicit profile assignment in their operator configuration.
- **Output format**: External tool invocations return the standard Core `ExtensionResult` structure with `ok`, `source_type="external_mcp"`, `extension_id`, `provider`, `tool`, `outcome`, `content`, `structured_content`, `truncated`, `limits`, `artifact`, `error`, and `message`.
- **Advisory routing**: The execution router integrates external tools via `external.mcp` candidates when operator intent mappings match. Determinism is capped at 4, preserving native priority on ties. Router recommendations are advisory and do not execute external tools automatically.

`MCP_MAX_RUNTIME_ADMISSION_RECORDS` bounds each durable resource/capacity request table (default 10000, range 1–100000). New admissions prune only the oldest released records; when unresolved records fill the quota, admission fails before dispatch and existing fences remain. A resource request permits at most 256 claims and 64 KiB of UTF-8 keys. Workflow capabilities additionally require the current live lease, matching attempt/execution admission, and no cancellation request.

Before upgrading workflow storage to schema 10, stop admission, drain the runtime and durable workers, and make a consistent SQLite backup (including WAL through SQLite backup facilities). Legacy unlinked active/pending capacity is preserved and active claims are quarantined for reconciliation. Schema-9 binaries refuse the newer database: rollback requires the saved schema-9 snapshot only when no later effects occurred; after later effects, retain the newer evidence and repair forward. Quarantined resources or capacity make server health degraded.

Managed foreground commands, analyzer subprocesses, and durable jobs require native process-tree ownership before executing user code. Disabling Windows Job Objects or POSIX process groups therefore rejects these managed calls before dispatch; unmanaged low-level executor calls retain their explicit fallback contract. Workflow-owned subprocesses additionally require the current durable `may_dispatch` barrier. An operator resource resolution cannot release a claim with unsettled child capacity; identity-matched capacity reclamation requires prior confirmed owned-tree cleanup, and resource uncertainty still needs separate recorded resolution. Opaque child permits have no PID identity and therefore cannot use death proof. After the parent request is quarantined, an operator may settle exact linked admission IDs through `WorkflowStore.release_unidentified_resource_capacity` with bounded evidence; PID-identifiable rows are rejected, unknown or foreign IDs fail atomically, and repeated settlement is a no-op. The released row retains the operator evidence in its reason.
