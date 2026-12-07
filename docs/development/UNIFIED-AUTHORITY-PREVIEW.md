# Unified transactional authority preview

This is an isolated engineering preview, not a production migration or release claim.

## What is implemented

- An explicit prepared `authority.sqlite3` contains both job and workflow schemas; schema 1001 and the component-version table prevent ordinary legacy stores from silently interpreting it.
- Job/Workflow stores and an isolated stdio MCP runtime can use the same SQLite WAL database. The default split layout remains unchanged.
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

Windows targeted regression: 67 passed, 2 platform-specific skips across job worker, offline rehearsal, shared authority, workflow crash and retention tests. Full mypy (373 files), Ruff and complexity budget passed. Tests inject SQLite ledger insertion failure, cancellation before dispatch and actual subprocess termination before/after commit. The tests verify rollback/commit durability, not exactly-once external effects. Hosted Windows/Linux CI must still verify this candidate.

For existing state, `scripts.authority_rehearsal` copies explicitly quiescent offline source databases to a non-runnable schema-1000 snapshot. It preserves rows, IDs, queue order and capacity records, rejects unresolved operations, and validates integrity. It deliberately does not migrate job output directories or activate a runtime. The schema-1001 builder only prepares empty state.

Remaining before production cutover:

1. Atomically bind job claim and resource/capacity reservation; shared database location alone is not an atomic admission protocol.
2. Atomically settle job terminal state and resource/dispatch release where the ownership evidence permits; quarantine unresolved external effects.
3. Build a verified offline migration of artifacts and all related state, namespace versions, rollback compatibility and an old-writer fencing procedure. Do not mix versions.
4. Exercise cancellation races, multi-process contention, crash windows, replay protection, recovery across old/new builds, full platform tests and long-duration soak on the exact candidate.
5. Integrate supervisor/transport/runtime monitoring only after the above gates. No production state has been migrated.

Neither the resource claims nor the shared database constitute an OS sandbox or a multi-tenant authorization boundary.
