# Interaction v0.12.0: R6 checkpoint

Date: 2026-12-09
Branch: feat/unified-interaction-v012
Local HEAD and GitHub main: d645328933d242de3f3b6a22bd07224273eb32ba
Status: dirty development worktree, NOT a release candidate.

## Implemented and verified

- Owned one-shot Windows UIA worker with bounded typed JSON protocol, existing Job Object ownership, watchdog, and inherited desktop admission. Parent retains claim until cleanup is proved; child uses the existing recovery journal, not a second authority. Legacy API remains unchanged. Process startup adds latency; no product performance claim.
- Real WPF toggle on/off, select, expand, collapse, with independently recorded application effects. Prior real WinForms click/fill/clear preserved. The R5 in-process COM crash is addressed on the new isolated path, not declared eliminated for legacy APIs or all app controls. Incomplete native identity still fails closed.
- Actual UIA worker abrupt exit after verified native checkbox effect, before terminal receipt: one independent effect, durable uncertain result recovered, no replay in same or new engine. Worker timeout and failure cleanup also tested.
- Browser scoped directly embedded visible unique named same-origin iframes, open Shadow DOM, scoped labels and bounded traversal; ambiguous root/frame match rejects, hidden/editable fixture data masked. Nested/cross-origin/closed scopes remain unsupported.
- Browser type, allowlisted single key press, scroll into view, URL and viewport verification; native radio and explicit forbidden-link predispatch rejection tested by HTTP oracle. This is not a general network sandbox or proof of redirect isolation.
- Existing deterministic ExecutionRouter policy at approval and dispatch; conservative semantic-only routes, no raw/external fallback and no self-approval.
- Rejected native actions persist exact owner/request identity and evidence in the existing journal; verified and not-dispatched receipt replay survives restart and compaction. Exact receipt verification is read-only. Complete cancelled/uncertain receipt semantics and retention/mixed-version writer validation remain open.
- MCP opt-in preview adds interaction_act (requires independent trusted local grant), interaction_verify, interaction_run (read-only plan). PlanInput maps JSON arrays to immutable PlanSpec, preserves reference checks. SDK integration tested with real Chromium, denied unauthorized action, verified approved effect, duplicate and cross-owner checks. No independent production approval UI, remote mutation plan, durable task admission or real ChatGPT reconnect acceptance yet.

## Fresh verification

- Python-only: 402 passed, 0 failed/errors/skips, 81.69s.
- Rust-enabled using existing verified wheel: 402 passed, 0 failed/errors/skips, 81.31s.
- Real native interactions enabled, explicit backend preflight confirmed. Targeted all interaction tests plus recovery journal/reconciliation, desktop UIA, browser manager/registry/semantic registry, native acceleration and registry candidate.
- Ruff pass; Mypy 429 files pass; complexity budget 34 existing high-complexity functions, zero regressions; git diff --check pass (CRLF normalization warnings only).
- main.py --check: default 158, MCP_INTERACTION_PREVIEW=1 165, unique tool names. Version remains 0.11.0 until release gates.
- Machine evidence: docs/benchmarks/evidence/2026-12-09-interaction-baseline/checkpoint-r6.json (60 source hashes and JUnit hashes). Job 32f1da9662334464ad71f208cf2b31d6 completed exit 0.
- Full repository suite was not rerun in R6. No new Rust kernel or comparative product speed claim. Formal acceptance manifest unchanged; 60 cases not_run, 180 independent trials outstanding.

## Remaining release gates

| Phase | Status | Open |
|---|---|---|
| P00 | Partial | End-to-end baseline, COM/FFI cost, RSS |
| P01 | Partial | Production approval channel, durable plan and transport parity |
| P02 | Partial | Full discovery/window/focus, clipboard, physical input and session ownership |
| P03 | Partial | Complete tree/ancestry, nested frame scope, pagination/delta, labeled locator corpus |
| P04 | Partial | Remaining browser actions and UIA patterns, real app coverage and raw input guards |
| P05 | Partial | Full receipt states and durable workflow integration, reconciliation, retention, mixed writers, complete fault matrix |
| P06 | Open | Real vision provider and guarded visual effects; requires P05 |
| P07 | Open | UI memory, recipe, context delta and measured reduction; requires P05 |
| P08 | Partial prototype | Durable task runner, authorized planner, resume, real apps, actual ChatGPT |
| P09 | Open | Earlier gates, formal 180 trials, exact SHA CI, real 1/24/72h soak, independent audit, distribution |

N00/N01/N03 remain partial; N04/N06/N07/N09 open. No release, commit, push, merge, or active-service restart. Do not deploy mixed old/new recovery writers. All gates remain assigned to v0.12.0, not deferred to v0.13.
