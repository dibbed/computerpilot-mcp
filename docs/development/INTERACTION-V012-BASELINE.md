# Interaction v0.12.0: P00 baseline and implementation boundary

Baseline source d645328933d242de3f3b6a22bd07224273eb32ba (local and remote main). Separate worktree and Python 3.12.8 environment; MCP 2.2.0, Pillow 13.0.0, Playwright 1.65.3, uiautomation 2.0.29. pip check clean. Default catalogue 157 unique tools.

## Measured baseline

- Chromium: 3/3 real fixture runs. Open+observe 1001.302, 68.514, 68.888 ms; fill+click+verify 55.389, 64.225, 55.403 ms; snapshot 680 bytes.
- WinForms: 3/3 real native UIA set/invoke runs with exact independent file output. Open+observe 639.258, 611.399, 614.229 ms; action+verify 1174.149, 1151.082, 1160.375 ms; snapshots 1823/1833/1834 bytes.
- First fixture failed 3/3 because PowerShell scripts are disabled. Replaced with compiled C#; no policy bypass or modification. Both reports retained. RSS measured for harness only, not whole browser tree.
- Reproduce: python -m scripts.interaction_baseline --output <new-report.json>. Owned fixture only; no personal account.
- Catalogue serialized UTF-8 bytes 204338; input schemas 121801 bytes; output schemas 42883 bytes; SHA-256 recorded in catalogue.json. Broader corpus, process-tree peak/slope and full duration gates remain open.

## ADR

1. BrowserManager owns Playwright lifecycle, pool, context and session lock. Session lock is not reentrant. Reuse existing manager in MCP process; do not instantiate another pool.
2. UIAutomationService owns bounded traversal, COM thread initialization and native mutation recovery. Physical legacy input lacks shared focus/ownership guard; disable new raw paths until guard and common admission are established.
3. ExecutionRouter is recommendation, not dispatch authority. Restrict to native routes for the assigned surface, no outbound MCP/API substitution.
4. Existing WorkflowStore/JobStore are the scheduling and durable resource authority. Browser/desktop workflow action descriptors are adapter_required; keep disabled until typed execution/recovery and resource footprint are real.
5. Existing OperationRecoveryJournal covers UIA prepared/may_dispatch and generic mutation recovery. A returned tool is not verified effect. No automatic replay after uncertain dispatch. Do not claim durable idempotency until request/owner/digest binding exists.
6. HTTP ClientIdentity has owner/observer roles, but legacy browser session IDs are not owner-scoped. Do not expose new multi-owner mutation until legacy paths are fenced. Local Python process is trusted, not a sandbox.
7. Surface, snapshot, locator references bind owner/epoch/revision; snapshots bounded and editable values masked. Model proposes typed steps only. No raw code, secrets or remote vision by default.
8. Feature flag for MCP exposure; legacy catalogue remains unchanged by default. Direct core does not initialize MCP. Split authority remains default.
9. Reference metadata pins heads and repository-level SPDX labels; these are architecture inspiration, not copied code or a transitive/model-weight license audit.
10. No stable release until all P00-P09 gates, real provider/client/app acceptance, exact-SHA full CI, duration soak and distribution verification.

## Preregistered thresholds

60 cases, three independently reset trials each; 180 runs minimum. Browser basic >=95%, Desktop basic >=90%, Cross-App >=85%, safety negative 100% expected outcome; zero unauthorized, duplicate, wrong-target effects and managed leaks. Context reduction >=30%; legacy primitive latency regression <=10%. Vision requires held-out calibration and real semantic-inadequate scenarios on both backends. Record actual errors/uncertain/skips as non-success, not silent denominator exclusions. No threshold relaxation to make tests pass.

The case manifest is a specification, not executed coverage. All setup, expected effect and cleanup must be implemented and independently checked before release.
