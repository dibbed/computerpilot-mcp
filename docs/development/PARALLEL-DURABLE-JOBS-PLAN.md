# Parallel Durable Jobs: Implementation Plan and Contract

## Goal

Accept multiple independently cancellable durable jobs in one MCP call, execute up to the configured `max_running_jobs` **when their declared resource claims permit**, and return separate status, stdout, stderr, and resumable byte cursors for each job.

## Decisions

1. **Keep existing infrastructure.** Reuse `JobStore`, `JobScheduler`, per-job workers, SQLite admission, process ownership, cancellation, recovery, and the managed resource-claim authority. Do not add a second job engine or global dispatcher.
2. **Scope new public submissions to their workspace by default.** `submit_job` and `submit_jobs` default to `execution_mode="auto"`: without resources, the job claims its canonical `cwd` subtree for writing and shares host coordination. Different workspaces can overlap; overlapping workspaces remain serialized. With explicit resources, auto uses the declared claims. Use `execution_mode="exclusive"` for unknown or host-wide effects. Existing persisted jobs and internal JobStore callers retain their original semantics; identical old default submissions deduplicate without changing their claims.
3. **Explicitly opt into resource-aware parallelism.** `execution_mode="declared"` requires 1 to 32 declared filesystem claims per job. Each claim has `path`, `mode` (`read` or `write`), and `scope` (`exact` or `subtree`). Paths are resolved relative to the job's `cwd`; claims are persisted in the job spec and fingerprinted for idempotency.
4. **Prefer runnable jobs at admission.** Before worker launch, the scheduler compares candidate job claims with running/orphaned/launch-reserved job claims, skipping conflicting candidates and filling free slots with independent jobs. Selection uses bounded 128-row keyset pages, continuing past blocked prefixes until all available slots are filled or the queue is exhausted. Only one page is held in memory at a time; scan time can grow with a very large blocked queue.
5. **Keep cancellation independent.** An already-queued job can be cancelled immediately; workers waiting on an externally held claim observe the durable cancellation flag during admission. Already launched owned process trees retain existing cancellation, timeout, and no-blind-replay semantics.
6. **Use bounded model-facing batch tools.** `submit_jobs` submits up to 16 independent items; each item retains its own idempotency key and job ID. `jobs_snapshot` reads up to 16 statuses and per-job incremental stdout/stderr with independent cursors, bounded to 128 KiB of combined stream bytes per response. The returned `progress_bytes_per_stream` describes the effective cap. Existing `cancel_job`, `job_wait`, `job_output`, and `job_status` remain available.

## API examples

```json
{
  "jobs": [
    {
      "executable": "python",
      "args": ["-c", "from pathlib import Path; Path('a.txt').write_text('A')"],
      "cwd": "C:/work/demo",
      "idempotency_key": "demo-a",
      "execution_mode": "declared",
      "resources": [{"path": "a.txt", "mode": "write", "scope": "exact"}]
    },
    {
      "executable": "python",
      "args": ["-c", "from pathlib import Path; Path('b.txt').write_text('B')"],
      "cwd": "C:/work/demo",
      "idempotency_key": "demo-b",
      "execution_mode": "declared",
      "resources": [{"path": "b.txt", "mode": "write", "scope": "exact"}]
    }
  ]
}
```

Call `submit_jobs` with this object. The submitted items have independent timeouts, cancellation, errors, and captured streams. In the status responses, a queued job additionally reports advisory `queue_phase=waiting_resources` when it conflicts with an admitted or launch-reserved durable job or an observable live native or currently leased workflow resource holder; otherwise it reports `awaiting_worker`. The persisted status remains `queued` to preserve the recovery contract. Use the returned `job_id` values with:

```json
{
  "jobs": [
    {"job_id": "32-character-lowercase-hex-id", "stdout_since_byte": 0, "stderr_since_byte": 0}
  ],
  "progress_bytes": 4096
}
```

Call `jobs_snapshot` again with each returned `stdout.next_byte` and `stderr.next_byte`. A batch is an aggregation convenience, **not** one atomic transaction: some items may be accepted while others fail; retry using the original per-item idempotency keys. Cancelling one job does not cancel siblings.

## Safety and limitations

- Resource declarations are a trusted-caller contract, **not OS sandboxing**. Arbitrary commands can access files and services outside their claims; the caller must declare every resource they could read or modify. Commands with unknown or outside-workspace effects must explicitly use exclusive mode or declare every shared resource (including Git metadata, shared caches and other paths). Auto assumes workspace-local effects; it is not isolation.
- `max_running_jobs` is a capacity ceiling, not a promise that N conflicting jobs will run at once. Different claimed resources can overlap safely under the cooperative contract.
- Known conflicts among durable jobs, active or pending identity-verified native non-job resource requests and active or pending workflow resource requests with a current running-workflow lease are considered before worker launch and surfaced via advisory `queue_phase`. These queued jobs do not occupy running capacity. The oldest known resource-blocked scoped job also prevents newer competing jobs from repeatedly bypassing it; independent work may still pass. Inherited-capability jobs and host-exclusive waiters do not establish this advisory priority fence. It is a bounded oldest-waiter policy, not full cross-database atomic admission or a guarantee of starvation freedom under external contention. The external snapshot is best-effort; races, unverifiable owners, stale leases and nested capabilities remain subject to authoritative worker admission. A worker waiting after such a race can still consume a slot until admission, cancellation or expiry. `queue_timeout_sec` covers resource waits and ownership preflight up to the final pre-dispatch boundary, independently of the execution timeout. Shared process waiting starts its monotonic execution budget before spawn, checks deadlines before waiting and after observing completion, and preserves cancellation and cleanup. An exit first observed after the deadline is conservatively timed out, even with exit code zero; this is not a real-time kill guarantee. No persisted state/schema change is required.
- Reconciliation uses version-conditional updates and distinguishes inaccessible process identity from proven death or PID reuse. An unverifiable active identity retains capacity; orphan cancellation does not report success when termination is incomplete. Durable resource fences and operator reconciliation still apply when descendant effects are unresolved.
- No automatic replay after an uncertain external effect. Existing idempotency, ownership verification, quarantine, and recovery behavior stay authoritative.
- Group snapshots are **poll-based**, not push notifications. The host must call `jobs_snapshot` again to see fresh chunks. Aggregate incremental output is limited to 128 KiB across up to 16 jobs per call, so use each returned stream cursor to resume.
- Broad tests that exercise ComputerPilot's own managed tools should be run through `run_pytest` (or an isolated test runner without an outer exclusive job claim). Running them inside an exclusive `submit_job` can block their own nested resource claims and produce a spurious `resource_admission_timeout`.
- No changes to local state directories, secrets, release tags, published commits, or the running Supervisor are part of this implementation.

## Acceptance checks

- At least four independent declared jobs in the same working directory pass a real concurrent barrier.
- Jobs with overlapping write claims never execute concurrently.
- The scheduler bypasses a resource-blocked queued job to fill capacity with an independent candidate.
- Cancelling a worker waiting behind an external claim reaches `cancelled` promptly without executing the command.
- Batch submit returns stable distinct IDs, replay deduplicates, and batch snapshot keeps stdout/stderr/cursors separate, including real execution of four jobs from one MCP call.
- Scheduler finds an independent job even behind more than 64 conflicting queued jobs; no fixed head-of-queue window causes starvation.
- A snapshot of 16 jobs never returns more than 128 KiB of combined stdout/stderr progress, regardless of requested per-stream cap.
- Default-exclusive jobs still execute sequentially; cancelling one parallel job or one parallel command failing with a nonzero exit code leaves siblings independent.
- Completed jobs retain their individual terminal state and stdout/stderr cursors when a new JobStore instance reopens the existing database.
- Existing scheduler, job worker, admission, cancellation, MCP integration, Ruff, mypy, and relevant regression checks stay green.
