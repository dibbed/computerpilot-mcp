# Unified transactional authority preview

This is an isolated engineering preview, not a production migration or release claim.

## What is implemented

- An explicit prepared `authority.sqlite3` contains both job and workflow schemas; schema 1003 and the component-version table prevent ordinary legacy stores from silently interpreting it. Earlier schema-1001/1002 preview copies are intentionally rejected; recreate them from disposable input rather than modifying the version marker.
- Job/Workflow stores and an isolated stdio MCP runtime can use the same SQLite WAL database. The default split layout remains unchanged.
- Fresh durable jobs reserve resources/capacity and claim the running status in one transaction. A durable job-to-request binding fences the exact worker and resource; a queued cancellation/expiry releases its linked pending request in the same transaction. Parent-capability jobs validate the current parent grant and claim the child atomically without taking ownership of the parent request.
- The fresh-job terminal status and resource release/quarantine are committed together after verified process cleanup. Cancellation/expiry at the final dispatch barrier also releases its own request atomically. Inherited jobs never release their parent's resources.
- The final job no-effect barrier and corresponding resource dispatch ledger row commit in the same `BEGIN IMMEDIATE` transaction. Cancellation/queue expiry before the barrier produces no ledger marker. A failed ledger insert rolls back the job phase.
- Existing split-mode worker ordering is preserved. The preview refuses mixed layouts, missing/unprepared databases, component schema mismatch, managed launchers, direct HTTP and external extensions. It must not be used by older builds.

## Reproduce

From the repository root, with the development dependencies installed:

    python -m pytest -o addopts= -q tests/test_authority_rehearsal.py tests/test_unified_authority_preview.py
    python -m scripts.prepare_unified_authority --output .agent_state/unified-preview

The parent directory must exist; the output directory must not exist. To launch a **disposable** direct stdio server on Windows PowerShell:

    $env:MCP_AUTHORITY_MODE = "unified-preview"
    $env:MCP_RUNTIME_STATE_DIR = (Resolve-Path .agent_state/unified-preview).Path
    $env:MCP_RUNTIME_MEMORY_DIR = "$env:MCP_RUNTIME_STATE_DIR/memory"
    $env:MCP_EXTENSIONS_ENABLED = "0"
    python main.py --transport stdio

On Linux use the same environment variables with export and absolute paths. Connect via a local stdio client; do not use the normal launcher or existing production state. The stdio regression submits a real command job, verifies the file effect, executes a workflow and asserts that both records exist in the same database with no split databases.

## Verification and residual risks

Windows targeted regression at the initial preview: 67 passed, 2 platform-specific skips. After CI regression fixes and atomic admission/settlement changes, 77 passed, 3 skipped across job worker, migration, admission, retention and shared authority; a later focused inherited-job check passed. Full mypy, Ruff and complexity budget passed. Tests inject SQLite ledger insertion failure, cancellation before dispatch and actual subprocess termination before/after commit. The tests verify rollback/commit durability, not exactly-once external effects. Hosted Windows/Linux CI must still verify this candidate.

For existing state, `scripts.authority_rehearsal` copies explicitly quiescent offline source databases to a non-runnable schema-1000 snapshot. It preserves rows, IDs, queue order and capacity records, rejects unresolved operations, and validates integrity. It deliberately does not activate a runtime. The separate schema-1003 builder now also accepts explicitly offline checkpointed copies and copies the exact job stdout/stderr inventory and optional worker.log, verifying SHA-256 and source database stability before publishing the candidate database last. It refuses unresolved state, linked files, unexpected output entries and existing destinations. The original copies remain the rollback source; general artifacts, memory, audit logs, live writer fencing and reverse migration are not covered.

Remaining before production cutover:

1. Extend fresh-job and inherited-job atomic admission evidence to long-running, multi-process contention and crash recovery. The normal worker paths now share transactions; some recovery paths still reconcile status and resource ownership separately.
2. Verify all crash and cleanup-failure windows, including stale worker/parent identities and inherited dispatch settlement, without narrowing unresolved effects to success.
3. Extend the verified offline job-output migration to general artifacts and all related state, and establish old-writer fencing and rollback compatibility. Do not mix versions.
4. Exercise cancellation races, multi-process contention, crash windows, replay protection, recovery across old/new builds, full platform tests and long-duration soak on the exact candidate.
5. Integrate supervisor/transport/runtime monitoring only after the above gates. No production state has been migrated.

Neither the resource claims nor the shared database constitute an OS sandbox or a multi-tenant authorization boundary.

### Offline-copy job history migration

    python -m scripts.prepare_unified_authority --source-dir PATH_TO_OFFLINE_COPY --confirm-offline-copies --output PATH_TO_NEW_PREVIEW

Both paths must be separate, with a pre-existing output parent; stop all writers externally and checkpoint SQLite before copying. The operator must protect both directories with appropriate OS permissions. The private migration report contains job IDs and output digests; do not commit it. The original database and outputs are unchanged. This is not a live upgrade or complete rollback mechanism.

Latest Windows focused verification: 99 passed, 5 skipped; full Ruff, Mypy (376 source files), and complexity budget passed. The two-worker test uses separate valid launch tokens and a real exclusive-create effect; both conflicting jobs succeeded without overlap. This is not a full-platform or long-duration acceptance result.

Schema 1003 adds an atomic dead-worker status/resource transition for linked fresh jobs. If the persisted pre-dispatch phase and absence of dispatch/capacity evidence prove no dispatch, reconciliation releases the linked request. Otherwise active linked requests are conservatively quarantined, rather than automatically retried. Terminal history cleanup preserves job output and its binding while the resource is unresolved. Four real subprocess abrupt-exit cases tested both sides of the barrier and both recovery orderings, including retention before/after explicit synthetic reconciliation. Windows focused regression: 133 passed, 6 skipped; full Ruff, Mypy (377 files), and complexity budget passed. This is not a full hosted matrix or proof that all OS-side effects have stopped.
