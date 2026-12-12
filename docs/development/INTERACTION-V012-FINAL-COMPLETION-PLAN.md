# ComputerPilot v0.12.0: bounded Stable completion plan

Status: implementation in progress; not a release certificate.
Baseline repair: `8cd32fc89c93d71b067ea62ad1e647db9b2001cd`.
Owner's direction: complete the agreed seven-phase plan, stop expanding scope, run development qualification on disposable CI runners, never on the personal workstation. Automatic upgrades must not promote an unqualified repair branch. Publication remains a separate explicit authorization.

## Execution map

```mermaid
flowchart TD
    A[Approved bounded release plan] --> B[Runtime defects and diagnostic evidence]
    B --> C[One optional bounded performance experiment]
    C --> D[Existing formal runner: dedicated records and release rules]
    D --> E[Freeze exact clean candidate SHA]
    E --> F{All required gates pass?}
    F -->|Verified blocking defect| G[Targeted fix and new exact SHA]
    G --> E
    F -->|Yes| H[Independent review and owner publication approval]
    H --> I[Publish and clean install / rollback]
    I --> J[Qualified PC upgrade and short health check]
    J --> K[Stop v0.12 development]
```

## Owner-approved policy implemented in schema 3

The executable schedule requires 260 formal executions. Rust runs all 60 cases three times. Python runs 50 cases once and ten safety cases three times. Kernel differential tests, selector propagation, supported-platform CI, independent per-trial evidence and zero safety violations remain mandatory. Historical results cannot qualify a new candidate.

Compare the same secure workflow under same-host ABBA with 30 measured executions per source, a fixed fixture, pinned software and verified effects. The ceilings are 425 ms p50 and 525 ms p95. Relative regressions against 8cd32fc on that host must stay at or below 5% p50 and 10% p95. Legacy timings are informational. Require at least 30% actual observation-context token reduction.

Require one-hour continuous 200-cycle soak for each supported mode in the final qualification, with raw RSS/handle/thread evidence, explicit resource-growth review and zero owned leaks. Defer continuous 24/72-hour reliability qualification until dedicated infrastructure and duration-proportional workload exist. Do not equate one-hour success with leak freedom. Document only actually qualified DPI/display scope; unqualified physical routes must be disabled/fail closed where appropriate, not advertised as verified. Retain independent human security review until explicitly amended separately by owner; AI analysis without an independent review of the code is not sign-off.

## Work packages and stop conditions

| Phase | Scope | Acceptance and stop condition |
|---|---|---|
| 1 Policy | This plan, executable rules and exact evidence binding | 260 exact identities; missing, duplicate, stale, failed and mixed-backend records cannot certify; no silent waiver |
| 2 Runtime | F4 bounded worker error/stage/exit diagnostics, F5 narrow pre-dispatch read timeout, F6 same-target effect identity | Reproduce before fix where feasible, verify sanitized diagnostics, no replay, no false verified result, legitimate distinct output predicates preserved |
| 3 Performance | At most one optional Playwright verification read-batching experiment | Compare equal security paths; preserve all visibility/identity/deadline/sensitivity semantics; adopt only if safe and measured improvement, otherwise defer |
| 4 Formal | Existing runner; seven foreground/Explorer cases, fresh process and independent effect/reset/cleanup evidence | All seven capabilities on both backends, exact scheduled repetitions, no invented conversions from dedicated JUnit totals |
| 5 Freeze | One clean candidate with final release version metadata | No optional code changes; only demonstrated functional/safety/installation blockers trigger new SHA |
| 6 Qualify | Same-SHA CI/native, approved formal matrix, paired performance, actual tokenizer, soak/resource review, security, clean installation and compatible rollback | All required evidence verified and bound to SHA; no passing claim from historical results; missing evidence blocks |
| 7 Release | Explicit owner authorization, publish exact tested artifact, protected-state backup and upgrade | Published hashes verified, installed version and MCP/tunnel health verified, rollback available; stop |

## Explicitly out of scope before Stable
Persistent or pre-warmed workers, native UIA rewrite, direct CDP rewrite, event-driven verification redesign, new Rust kernels, tool catalogue redesign, new acceptance framework, 24/72-hour stress qualification, unsupported hardware expansion.

## Current evidence
8cd32fc passed the focused Windows/Linux and real Chromium/recovery tests, 30-pair desktop benchmark, and same-host paired performance run 48968567123. The intermittent historical Fill uncertainty was not reproduced; root cause remains unproven. Earlier 4137c39 passed 318 non-foreground formal trials, 54 dedicated tests, and both one-hour soaks (48962424139, 48964702980). These are historical supporting evidence, not qualification of a later SHA. PR #135 remains draft. No merge, tag, publication or live upgrade is performed by this plan alone.

## Executable qualification evidence (implementation, not a certificate)

Use the existing Interaction dedicated qualification workflow on an exact clean
candidate: scope=formal-all (all 260 trials and raw artifact aggregation),
scope=soak-only (one uninterrupted hour per backend), and scope=measurements
(same-host ABBA, desktop benchmark, pinned model/tokenizer, locked dependency
audit). CI, Native Backend Acceptance, Platform Release Validation, PyPI/MCPB
clean installation and Release Packaging Smoke have independent same-source runs.
No prior-source success can substitute for this candidate.

The aggregate CLI accepts --release-evidence pointing to a JSON object with
source_sha, runs (numeric GitHub run IDs keyed by ci, native, platform, packaging,
pypi, mcpb, formal, soak, measurements), and optionally review (numeric pr and
review_id). Use --require-release-ready to require every gate rather than only
formal trial certification. The verifier reads GitHub directly with read-only
gh API requests and checks official repository, exact source, workflow path,
complete successful required jobs and required nonexpired artifacts. Raw
performance/context and both backends' partition evidence are still required.
The `verify-evidence` dispatch scope takes this JSON as the `evidence` input
and downloads the six partition directories, the paired ABBA reports and the
tokenizer sample file. Use the complete reports as uploaded, without changing
line endings. The verifier compares the bytes it parsed with the SHA-256
digests of authenticated run archives and rechecks their raw members.
It recomputes both soak summaries from the events and inspects CI JUnit,
native wheel parity and reproducibility, package manifests, installation
reports and the Windows and Linux backup/restore proofs. Without a review,
the job checks the automated gates only and leaves release readiness false.
With a review the job requires every gate. It cannot publish a release. The report retains the eight parsed input digests and the exact attempts of all nine authenticated workflows. The v0.12.0 Stable publisher requires an explicit owner dispatch on `main` with the reviewed candidate SHA and this fully approved verification run ID, revalidates the report and its underlying evidence, and refuses stale attempts or revoked approval. A commit subject alone cannot publish v0.12.0. Preserve the exact qualified SHA when promoting to `main`; any changed SHA must be requalified. Existing main-push validation and native-wheel provenance remain required.

Platform validation creates a synthetic completed job and workflow using the
v0.11.0 source at `144788c0b6691177ff2ecba8a25e5f542d57210c`. It hashes the
offline backup, migrates to a separate inactive preview, verifies the output,
restores the original bytes into a fresh directory and reopens them under the
previous runtime. The rehearsal covers these stores and synthetic outputs.
It does not cover live state, credentials or in-place downgrades.

Independent human review remains required. An authorized independent reviewer
outside the implementation session should approve the exact candidate PR and
include the following explicit scope and actual evidence links in the review
body (replace all placeholders; never use this example as evidence):

    ComputerPilot-v0.12.0-qualification: <exact SHA>
    human_review: approved <independent security audit HTTPS link>
    docs: approved <reviewed documentation HTTPS link>
    rollback: approved <actual disposable rollback rehearsal HTTPS link>
    soak_resources: approved <exact GitHub Actions soak run URL>

GitHub review identity is checked for current approval, exact commit and an
authorized account distinct from the PR author; that is an attestation of the
reviewer's human judgment, not automated proof of the audit or the referenced
rehearsal. Reviewers must actually inspect the evidence and be independent.
Soak continuity alone does not establish acceptable resource growth. Do not
approve rollback without exercising a compatible backup/restore procedure on
disposable state. No review or publication approval is created by the automation.
Explicit owner permission to publish/upgrade remains separate.
