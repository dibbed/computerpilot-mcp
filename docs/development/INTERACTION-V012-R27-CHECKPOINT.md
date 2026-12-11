# R27 Foreground input and Recovery hardening

Not a release approval. The existing physical-input opt-in and equal-medium-integrity
guard remain unchanged. No production service, personal desktop, or scheduled local
task was started.

## Evidence and limits

R26 hosted run 48547720560 failed both foreground lanes. The Rust lane recorded
runner integrity RID 12288 (High), then the least-privilege worker reported
RuntimeError before the physical qualification could proceed. Do not treat this
environment failure as a product test pass. Earlier R25 Explorer and one-hour
soak evidence belongs to its original source. No current-source GUI acceptance.

Changes:
- A Unicode scalar, including a supplementary-plane character, is sent as one
  bounded batch. Invalid surrogate text is rejected before any batch. The focus
  and idle-key guards remain in force. A partial batch is still uncertain;
  zero reported insertion does not trigger a new synthetic release.
- Correlated recovery writes require matching operation start and writer PID,
  including process-generation comparison when recorded. A repeated native
  may-dispatch checkpoint is rejected instead of becoming another dispatch grant.
  Existing prepared-stage idempotence and read-only receipt replay are preserved.
- Explicit operator-dedicated Windows foreground qualification, exact source
  SHA, exact 24 fixture identities, independent owned test processes, and
  stop-on-failure/skip. Explorer provisioning remains hosted-only. Real input
  tests now include supplementary Unicode. No change to release acceptance counts.
- Added regression checks. Initial CI for cee38fa reported Ruff RUF043 in the
  test pattern; corrected before current candidate publication. Local
  ComputerPilot tunnel was unavailable; current-source verification relies on CI.

## Dedicated foreground qualification (operator-provisioned disposable VM only)

Use an interactive, unlocked Default desktop, ordinary medium-integrity account,
96 DPI for pointer tests, empty clipboard, no concurrent user or agent input.
Use a clean checkout of the exact reviewed candidate, isolated dependencies and
the matching native wheel for Rust. Do not run this on a personal workstation.
From the checkout in PowerShell, with the reviewed exact commit checked out:

```powershell
$sha = git rev-parse HEAD
python -B -m scripts.interaction_dedicated_acceptance --dedicated-windows-host --source-sha $sha --suite foreground --backend python --output "$env:TEMP\cp-foreground-python"
python -B -m scripts.interaction_dedicated_acceptance --dedicated-windows-host --source-sha $sha --suite foreground --backend rust --output "$env:TEMP\cp-foreground-rust"
```

Choose new output directories; do not overwrite old evidence. Each backend
must report 24 unique passes, no skips/errors/failures, unchanged source, and
owned cleanup. If physical or clipboard state is uncertain, stop, preserve the
evidence and inspect it; do not replay or clear quarantined resources blindly.
These are synthetic foreground qualification runs, not formal release approval.

## Recovery semantics

Before the durable dispatch barrier, a conclusive refusal can be recorded as
not dispatched. After the barrier, missing or incomplete effect evidence remains
uncertain. Inspect the same owner-bound receipt, never resubmit under a fresh
identity to bypass a fence. Verified receipts are read-only on exact retry.
This patch does not prove complete fault/old-writer/cancellation/retention
coverage, nor automatic recovery of arbitrary OS input state after a crash.
The formal acceptance manifest remains unchanged.
