# Troubleshooting

## Start with the built-in diagnostics

Server construction and tool registration:

```sh
python main.py --check
```

Health smoke:

```sh
python -m scripts.health_check --json
```

Full local Doctor:

```sh
python -m scripts.doctor --mode local-http
```

Tunnel Doctor:

```sh
python -m scripts.doctor --mode tunnel --profile <profile>
```

## The launcher runs the full Doctor again

Startup validation uses a fingerprint of relevant runtime inputs. Source, dependency, environment, tunnel-runtime, or configuration changes can invalidate the cached successful check.

A full Doctor after a meaningful change is expected.

## Native Read Batch activation on Windows

The default Windows `full` catalog has 157 native tools. Set
`MCP_NATIVE_READ_BATCH_ENABLED=1` before runtime startup to add `native_read_batch`.
This is an opt-in operational setting, not a requirement for a working MCP server.

On a **healthy, running** Tunnel Supervisor, use the reviewed script in this
same workspace:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\activate_native_read_batch.ps1 -CheckOnly
```

`-CheckOnly` checks tracked Git state, the local active-work guard, a unique
158-tool startup catalog, and full Tunnel Doctor without stopping the current service.
The `CheckOnly` invocation must run in an ordinary, independent PowerShell
session, **not** as a detached child of an MCP-owned job.

After preflight passes, execute the same script without `-CheckOnly` in a separate
operator PowerShell session. It saves the original settings bytes under
`.agent_state/native-read-batch/`, asks the authenticated loopback panel to
gracefully drain the existing Supervisor, and restarts the **existing** `START_MCP.bat`
in this workspace. It does not copy a repository or install another Tunnel.

The live switch intentionally disconnects MCP and its Tunnel temporarily.
Do **not** spawn it from a long-running MCP tool call or a managed subprocess.
If a script must be started via a desktop automation integration, remove
`COMPUTERPILOT_INTERNAL_RESOURCE_CAPABILITY` from the detached launcher's
environment first. This short-lived internal capability is valid only for its
original owning operation; leaking it into a new Supervisor can cause Doctor
`resource_capability_invalid` failures and crash-restart loops. Never bypass
the capability check itself.

Check `.agent_state/native-read-batch/status.json` after reconnect. The script
restores previous settings bytes and attempts the original service launch if the
new service fails readiness. A `healthy` status means only the local Supervisor
and Tunnel are healthy. **It does not establish that ChatGPT refreshed its tool
catalog or that Batch improves real-world latency.** Refresh/reconnect the
ChatGPT plugin, then verify 158 native tools in `discover_tool_domains.tool_counts.native` and invoke
`native_read_batch` from the refreshed catalog before accepting the feature.
If the old catalog persists, stop and investigate rather than creating a second
Supervisor. The existing `uv.lock`, `.secrets/`, and other runtime data must be
preserved.

## Tunnel mode says the API key is unavailable

Provide:

```text
.secrets/control_plane_api_key.txt
```

or set `CONTROL_PLANE_API_KEY` in the environment.

Local HTTP mode does not require a tunnel key.

## Tunnel runtime cannot be installed

Check:

1. network access to the official `openai/tunnel-client` release;
2. the requested `MCP_TUNNEL_VERSION` if pinned;
3. whether `MCP_TUNNEL_UPDATE_REQUIRED=1` is intentionally enforcing freshness;
4. `.agent_state/tunnel-runtime/` metadata/log evidence;
5. `python -m scripts.doctor --mode tunnel --profile <profile>`.

A fresh install without a verified managed cache fails closed if the runtime cannot be downloaded and verified.

## Port 8765 or 8766 is already in use

These are the default loopback ports for local HTTP MCP and the control panel.

Check whether another ComputerPilot MCP supervisor/runtime is already active before terminating anything.

## Tunnel mode reports port 8080 in use

The managed tunnel runtime can use a local admin/readiness service on port 8080.

On Windows, inspect before terminating:

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue
Get-Process -Id <PID>
```

## Browser tools are registered but Chromium does not launch

Install the optional dependency and browser runtime:

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m scripts.doctor --mode local-http --browser
```

Doctor reports the Playwright package and the disposable Chromium launch separately. Add `--codebase-memory` to check an MCP connection and then Git watcher behavior independently. This probe requires Git and a supported Codebase Memory executable on PATH (0.12.1), and uses temporary state and a disposable repository.

## Verify a Supervisor restart

Check the panel's **Local Startup Check** or the `local_startup_status` and `local_startup_failure_reason` fields in `/api/status`. The startup result is for the current or most recent local process generation. In supervised local HTTP mode, `local_http_ready` also requires a response from the new generation on the loopback listener. The event log carries drain, launch, and readiness or failure milestones. After local startup passes, reconnect the actual client and call `server_health` to verify that the client transport delivers a result.

## LSP tools cannot start

### Pyright exits with `lsp_resource_exceeded` on a large workspace

The persistent LSP manager now enforces a 768 MiB per-session process-tree
RSS limit and a 3 GiB aggregate limit. These are intentional safety bounds,
not invitations to disable resource admission. A workspace containing generated files can exceed it even when
Git ignores those files: `.gitignore` is not a substitute for Pyright's
own include/exclude configuration.

Create or review a `pyrightconfig.json` (or the `[tool.pyright]` section in
`pyproject.toml`) to include the actual source directories and exclude
generated outputs, temporary worktrees and other disposable artifacts.
Pyright takes `pyrightconfig.json` precedence over `pyproject.toml`.
Preserve importable first-party packages and any directories intentionally
needed for analysis. Excluded files may still be analyzed when imported.
This repository keeps its tracked Python sources under the source-focused
`pyrightconfig.json` and explicitly excludes local `output/` and
`.worktrees/` artifacts.

Recheck `language_diagnostics` and `document_symbols` on the actual
workspace root, then inspect `server_health.lsp` for a ready session,
resource usage and failure counters. Avoid pointing LSP at an untrusted
parent directory to work around the issue. This change scopes analysis; it
does not authorize bypassing provider SHA-256 pins or process ownership.

Confirm `pyright-langserver` is already available on `PATH` and that the runtime it needs is available:

- A pip-installed `pyright-langserver` launcher resolves Node through `PATH`. Install Node, or use `python -m pip install "pyright[nodejs]"` for a bundled runtime.
- A direct Node provider configuration uses the pinned `node` executable plus the Pyright language-server entrypoint.
- Persistent providers require a reviewed local configuration file; start with the default one-shot mode while diagnosing.

Check that the language-server executable has not changed if a persistent provider is pinned by SHA-256. The MCP intentionally does not install an LSP server or execute arbitrary caller-supplied language-server commands. On success, a real Pyright session should return document symbols and diagnostics; cleanup must leave no owned provider process behind.

## A new tool does not appear in the client

Some MCP clients cache the tool catalog for a connection lifetime.

Restart/reconnect the MCP client after a server tool-schema change.

Also check `MCP_TOOL_PROFILE`: a smaller profile may intentionally omit the tool's domain.

Use `discover_tool_domains` to inspect the active profile and platform capability set.

## A long ChatGPT turn looks stuck but the local MCP is still running

Open the loopback control panel at `http://127.0.0.1:8766/` and inspect **Transport Health** before restarting anything.

The Supervisor reads the managed tunnel runtime's detailed health endpoint and keeps these failure classes separate:

- `HEALTHY`: control-plane polling and local transport components are healthy;
- `UPSTREAM_IDLE`: polling is healthy, but no new upstream command has reached the local transport recently;
- `POLL_STALLED`: the current control-plane poll exceeded the runtime-reported deadline plus the configured grace period;
- `CONTROL_PLANE_BACKOFF`: polling reports failures/backoff but has not crossed the stall threshold;
- `QUEUE_BACKPRESSURE`: local queue pressure can intentionally pause polling and must not be mistaken for a dead poll loop;
- `DISPATCH_STALLED`: the dispatcher is not accepting work normally;
- `RESPONSE_DELIVERY_STALLED`: response delivery is not in a healthy accepted state;
- `MCP_STALLED`: a local MCP tool call has remained active beyond the diagnostic threshold.

`UPSTREAM_IDLE` is evidence that the local transport is still healthy; it does **not** trigger automatic recovery. Only a repeated, confirmed `POLL_STALLED` diagnosis is eligible for the conservative poll watchdog.

For timeline evidence, inspect the bounded rotated metadata log:

```text
.agent_state/transport-health.jsonl
```

The activity snapshot and transport history contain only timestamps, component state, counters, process/generation identifiers, and tool names. Tool arguments, results, file contents, typed text, and credentials are not written there.

If needed, tune or disable the watchdog with:

```text
MCP_TRANSPORT_UPSTREAM_IDLE_SEC
MCP_TUNNEL_POLL_STALL_GRACE_SEC
MCP_TUNNEL_POLL_STALL_CONFIRMATIONS
MCP_TUNNEL_POLL_WATCHDOG
MCP_TOOL_STALL_SEC
MCP_TRANSPORT_HISTORY_INTERVAL_SEC
```

## An operation is `uncertain`

Do not rerun it blindly.

Use:

1. `list_uncertain_operations`;
2. `inspect_uncertain_operation`;
3. `reconcile_operation` with an applicable postcondition.

If the persisted evidence still cannot determine the result, use explicit acknowledgement and document the reason.

## ChatGPT appears to stop after a tool or background job

Check these states **without restarting or resubmitting**:

| Observation | Meaning | Safe next inspection |
| --- | --- | --- |
| `continuation.state=LOCAL_CALL_ACTIVE` | An MCP tool call is still executing | Inspect the active tool / bounded deadline |
| `JOB_ACTIVE` | A durable worker is running or orphaned | `job_status`, then short `job_wait` |
| `JOB_WAITING_RESOURCES` or `queue_phase=waiting_resources` | Job is queued behind a conflicting claim | Check `queue_wait_seconds`, `server_health.resource_admission` |
| `JOB_FINISHED_NO_NEXT_POLL_OBSERVED` | Local job reached terminal state, no later MCP request observed | Read that job's actual terminal status and output |
| `UPSTREAM_IDLE_AFTER_ACCEPTED_RESPONSE` | Tunnel accepted last response; no newer request locally observed | Preserve evidence; hosted continuation is **unknown** |
| `TRANSPORT_RESPONSE_UNCERTAIN` | Delivery failed/expired or was explicitly rejected | Reconcile side effects before any retry |
| `UNKNOWN` | Incomplete/stale/ambiguous evidence | Check generation, timestamps, JobStore and Tunnel history separately |

The control panel's **Continuation** check summarizes this read-only
state. Tunnel `UPSTREAM_IDLE` with healthy polling and an empty queue
does not mean the local MCP is hung. A successfully accepted Tunnel
HTTP response is not proof that the ChatGPT model consumed the reply.
If no later local MCP request is observed, the hosted continuation reason remains unknown.
Never automatically restart a healthy Tunnel merely because ChatGPT
has not issued another tool call.

For example, if a test Job ended with `status=failed`, `exit_code=1`
while ChatGPT was silent, a new conversation turn can request:

> Read the latest relevant durable jobs with `list_jobs` and `job_status`;
> retrieve their existing output, report the real exit code, and continue
> from saved evidence. Do not rerun any possibly completed side effect.

The current continuation classifier correlates the most recent local
job by **time only**, not by hosted conversation identity. A failed test
suite is not proof of a hung worker; a `resource_admission_timeout`
means the blocked terminal command never started. Long direct test
calls may exceed the caller's response budget; use `start_verification`
or `submit_job` with short, bounded polling instead. Avoid including
prompt text, secrets, raw command arguments, request bearer IDs or
unredacted output in public bug reports.

## A durable job is silent

Check:

- `job_status`;
- `job_wait` after the latest known version;
- `job_output` using the returned byte cursors.

Long-running jobs are designed to be observed incrementally rather than requiring one giant output response.

When Codebase Memory reports `parse_partial`, check the exact path and ranges with `check_index_coverage` and read those lines from the file directly. A ready index can still miss declarations in an affected range.

## The panel previously printed `WinError 10053`

On Windows, a browser/tab refresh or another client can close the loopback HTTP connection while the Supervisor is writing a response. That can surface as `ConnectionAbortedError: [WinError 10053]`.

v0.4.0 treats disconnects during response/header/download writes as a normal client lifecycle event, closes that connection, and avoids printing a server traceback. The catch is scoped to socket response delivery so unrelated Supervisor/backend exceptions are still visible.

If `WinError 10053` appears from a different subsystem or repeatedly without any client disconnect/refresh, capture the surrounding component/log context instead of assuming it is the handled panel case.

## Windows reports `WinError 1455`

Windows can return this while process-table APIs are under commit/pagefile pressure.

The supervisor treats process inspection as best-effort and keeps managed root-process cleanup separate from recursive process enumeration. If the error also occurs outside ComputerPilot MCP, inspect system memory/commit pressure and the Windows paging-file configuration.

## Local state looks large

Use `server_health` and the control panel to inspect resource/storage budgets.

Most generated stores have age/count/byte/TTL limits. Do not delete `.agent_state/` blindly when durable jobs, workflows, recovery evidence, or managed tunnel state matter.

## An older version rejects the workflow or jobs database

Version 0.9.0 migrates workflow schema 6 to 11 and job schema 3 to 4. Reusing that state with 0.8.0 is not supported. Drain all sharing processes, preserve journals/backups and use compatible binaries, or restore a consistent matching pre-upgrade state backup. Never delete claims, reset schema numbers or clear unresolved operations to force startup. See [upgrade and rollback](V0.9.0-RELEASE-NOTES.md#upgrade-and-rollback).

## Interaction journal reports `interaction_receipt_limit`

Each operation-recovery journal epoch enforces `MAX_INTERACTION_REQUESTS = 4096` durable interaction identities so replay detection cannot be silently evicted or recycled (`OperationRecoveryJournal._reserve_interaction`). When an epoch fills up, new dispatches fail closed with `interaction_receipt_limit`.

Before retiring or rotating a saturated journal, stop active writers and inspect `OPERATION_RECOVERY.interaction_epoch_status()`. Rotate or archive the journal only after `unresolved_interactions == 0` (`safe_to_retire: true`); never truncate or delete a journal containing unresolved (`uncertain` or `may_have_dispatched`) entries.

## Before opening an issue

Include:

- project version/commit;
- OS and architecture;
- Python version;
- start mode;
- exact command or MCP tool involved;
- minimal reproduction;
- sanitized logs.

Never attach `.secrets/` or raw local state containing sensitive data.

## Direct HTTP client authorization and MCPB

If a direct HTTP client receives 401, verify the expected bearer token, the private digest file and the selected server endpoint. A valid observer token does not authorize file reads or command execution in the per-client bearer mode. Do not retry mutations with a different token merely to bypass a grant. Authenticated direct HTTP is a standalone entrypoint, not a Secure Tunnel identity mechanism.

A source MCPB requires a dedicated absolute state directory outside the extracted bundle and UV support. Use the clean verification command in [Registry readiness](registry-readiness.md) to separate dependency resolution, catalog initialization and a synthetic read. A failed installation is not proof of an unsupported OS; record platform, interpreter and exact failing phase without exposing private state.

On Windows, a virtual-environment Python redirector can have a different PID from the actual interpreter. Use positive process identity when matching UI Automation windows; a launcher PID alone is not proof that the target window is absent.
