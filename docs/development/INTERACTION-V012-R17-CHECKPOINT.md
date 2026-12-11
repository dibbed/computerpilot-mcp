# Interaction v0.12 development checkpoint R17

## Source identity and completed work

- Exact tested source: `855d4fa468e856fcce03a4eb669756d1c502b2e0`.
- `fcccc04ad19cbc37f30128fae99cfdb36c4aa9a6`: production query reuses deterministic exact matching. Fourteen additional Unicode, ancestor, state, ordering, pagination and truncation checks preserve reference behavior.
- `855d4fa468e856fcce03a4eb669756d1c502b2e0`: lifespan-owned detached host-authorized task transport, separate trusted callback injection into the standard factory, explicit preview/capability gating, bounded active task admission and same-ID polling. Existing durable workflow ledger remains the authority. No default desktop or mutation approval is enabled. No caller-supplied path, HWND or approval claim grants authority.
- Local candidate clean checkout fast-forwarded from `5818638`; exact-source managed job `30960155aed44d8394fa40fbd27ee5a0` succeeded, 242 passed per explicit Python and Rust backend (484 executions total), source stable and clean before/after. Includes actual Chromium HTTP, owned Windows form, native cross-app transport, typed model proposal, query/delta, owner and recovery regression tests. This is a focused suite, not formal release acceptance.
- Isolated Python 3.12 environment from project requirements, MCP 2.2.0, Ruff 0.17.6 and Mypy 1.20.2; playwright 1.60.0 added for opt-in GUI tests. Ruff passed and Mypy reported no issues in 509 source files on matching precommit worktree. No global installation or production restart.
- Historical candidate `5818638`: regular CI all four jobs and Native Backend Acceptance all three platforms successful. This is historical evidence, not CI evidence for the new source. Exact current candidate runs: [CI](https://github.com/dibbed/computerpilot-mcp/actions/runs/48425265719), [native](https://github.com/dibbed/computerpilot-mcp/actions/runs/48425265613). Packaging smoke and PyPI/MCPB clean installation completed successfully at observation; other exact-source checks still pending.

## Real provider and context evidence

Pinned Qwen2.5-0.5B-Instruct-Q4_K_M weights, revision 9217f5db79a29953eb74d5343926648285ec7e67, SHA256 74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db; llama.cpp b6500, a7a98e0f, server SHA256 62e6a5fec588ff3ea6d26a507db4373e56c850db19b39239bd30f5e7d87751cd. Verified archive SHA256 73e00267e852e666a6fce2c3fb7a2603dd1934a37259f3f45c2c1b6983fa605a. Assets confined to ignored development storage; not distributed or required by runtime.

- Precommit worktree: real provider and authenticated HTTP cross-app job `1ecba78a3efc41b2b47086a6f4b48286`, 4 passed per backend, including three independently reset six-operation model goals with exact artifact and cleanup. Standalone proposal passed in exact candidate focused suite. Precommit results are not promoted to formal acceptance.
- Exact candidate context job `4878bf61dfec482fb92525e7c17c0476`: two native tests passed. Each executes 30 verified effects against 120 stable Chromium controls, reconstructs exact snapshots and checks actual pinned Qwen tokenizer.
- Raw per-step samples: [Python](../benchmarks/evidence/interaction-context-855d4fa-python.json), [Rust](../benchmarks/evidence/interaction-context-855d4fa-rust.json).

| Mode | Full bytes | Delta bytes | Reduction | Full tokens | Delta tokens | Reduction |
|---|---:|---:|---:|---:|---:|---:|
| Python | 964505 | 120326 | 87.52% | 265693 | 64613 | 75.68% |
| Rust-enabled | 964505 | 120326 | 87.52% | 265638 | 64496 | 75.72% |

The >=30% target is met for this measured repeated observation workload, including actual tokenizer counts, not full chat-template context or end-to-end task speed. UUIDs differ across independently reset observations. The same Python delta algorithm runs in both modes; do not attribute gains to a new Rust kernel.

## Query profiling

[Raw 30 paired sample experiment](../benchmarks/evidence/interaction-query-profile-5818638.json) compares previous production query with proposed matcher reuse on deterministic bounded synthetic observations (100, 1000, 5000 nodes). At 5000 nodes, role query p95 4.8991 -> 2.1915 ms (-55.3%); identifier query p95 3.9032 -> 2.9373 ms (-24.7%). The 100-node unfiltered p95 increased from 0.4555 to 0.6238 ms. Timing variance and external costs remain; these are not whole-task or qualified Rust speedup results. Preserve Python reference; do not activate unqualified Rust interaction kernels. N00/N03/N04/N06/N07 real path profiling and per-kernel decisions remain open.

## Development matrix and blocking release gates

The frozen manifest retains all 60 formal cases as not_run. Implemented independent development trial functions cover 50 distinct IDs: Browser 20/20, Desktop 12/20, Cross-App 9/10, Security 9/10. 150 trials per explicit backend. Full exact-source development pair was submitted as job `930894e2cba646179177b0366af6fa97`, running at checkpoint, not a pass. It uses actual pinned local model and does not opt into physical global input.

Missing trial IDs:
- desktop-switch, desktop-keyboard, desktop-hotkey, desktop-mouse, desktop-drag, desktop-explorer
- desktop-telegram-settings, desktop-telegram-draft
- cross_app-chatgpt
- security-focus-steal

Desktop modal and visual development trials have prior intermittent failures; do not weaken ownership, geometry or already-true predicate guards. Prior independent pair at 035b557 passed 147/150 in each backend; blocked-port fix and focused rechecks are separate evidence. Prior user-interference-like fixture trace and unknown effect were preserved, not replayed. A clean dedicated interactive host is necessary for positive physical input and real focus-steal, DPI/monitor, overlay and external app tests. No personal desktop or account is implicitly authorized by development access. Real Telegram test account and ChatGPT connector on a reviewed candidate remain required; SDK fixture HTTP is not the real client. Formal 180 trials, full real-path paired performance, all-phase threat-model/fault coverage, actual continuous 1/24/72-hour soaks on a dedicated host, independent audit and authorized publication remain open. No version bump, production change, main merge, registry publication or release. No phase is declared completely closed.

## Known execution limitations

Earlier global environment lacked current psutil/reportlab and had mismatched SDK/type tools; first model and broad collection attempts failed before qualification. The isolated clean environment corrected these failures. Earlier uncertain process operations were not acknowledged or treated as successful. The current successful exact-source job is independent evidence. The verified native wheel is the existing implementation (changed_bytes, scan_json_depth_utf8); no new interaction kernel is claimed.

Do not replace an unavailable or skipped trial with a synthetic substitute marked formal pass. Current source evidence is development only; no release authorization inferred.
