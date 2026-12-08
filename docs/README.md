# ComputerPilot MCP Documentation

This directory contains the public technical documentation and release evidence for ComputerPilot MCP.

## Start here

- [First-use workflows](START_HERE.md) — choose a suitable profile and a read-only smoke check.
- [Choosing an MCP server](COMPARISON.md) — documentation-based design trade-offs.

- [Installation](installation.md) — source/release setup, local HTTP, Secure Tunnel, browser prerequisites.
- [Engineering decisions](engineering-decisions.md) — design trade-offs and verification.
- [Detailed historical reference](reference-guide.md) — previous README, retained for compatibility details and historical evidence.
- [Architecture](architecture.md) — runtime components, state ownership, durability, and recovery boundaries.
- [Platform support](platform-support.md) — operating-system and architecture capabilities.
- [Tooling and workflows](tooling.md) — tool domains, profiles, and practical agent workflows.
- [Configuration](configuration.md) — common environment variables and resource budgets.
- [Troubleshooting](troubleshooting.md) — startup, tunnel, browser, catalog, recovery, and local-state diagnostics.
- [Release process](release-process.md) — CI/release gates, deterministic packaging, and publication rules.
- [Security policy](../SECURITY.md) — vulnerability reporting and operational security.
- [Contributing](../CONTRIBUTING.md) — development and pull request workflow.
- [Changelog](../CHANGELOG.md) — published release history.
- [Binary provenance](../BINARY_PROVENANCE.md) — managed tunnel-runtime verification model.

## Maturity validation

- [Engineering and product evidence](development/MATURITY-VALIDATION-2026-12-07.md)
- [Client integration](client-integration.md)
- [Executable demos](examples/product-demo.md)
- [Registry readiness](registry-readiness.md)
- [Duration soak and recovery verification](development/duration-soak.md)
- [Unified authority engineering preview](development/UNIFIED-AUTHORITY-PREVIEW.md)
- [Raw committed-source performance evidence](benchmarks/evidence/2026-12-07-dcd20ec/)

## Development contracts

- [Agent and contributor contract](development/contributor-contract.md) — scope, authority, safety and execution evidence.
- [Native tool authoring](development/MCP-TOOL-AUTHORING.md) — current registration, input/result, lifecycle and recovery conventions.
- [Extension authoring](development/MCP-EXTENSION-AUTHORING.md) — verified v0.8 extensibility contracts, transport, lifecycle, and safety boundaries.
- [Testing standards](development/TESTING-STANDARDS.md) — isolation, behavior checks, platform and release evidence.

## Cross-platform hardening evidence

- [Cross-platform runtime hardening report](CROSS-PLATFORM-RUNTIME-HARDENING-REPORT.md) — Linux acceptance, hosted matrix, browser/LSP/soak evidence, fixes and residual risks.
- [Windows native acceptance report](WINDOWS-NATIVE-ACCEPTANCE-REPORT.md) — native Windows terminal, Job Object, UIA, browser, LSP and soak evidence.
- [Linux deep integration audit](LINUX-DEEP-INTEGRATION-AUDIT.md) — real MCP integration, process ownership, recovery and migration scope.
- [Linux reliability hardening report](LINUX-RELIABILITY-HARDENING-REPORT.md) — reliability and soak measurements.

These reports describe the cross-platform hardening integration. They do not create a new release, tag or package; the latest published release remains v0.9.0.

## Release evidence

Current release evidence:

- [v0.9.0 release notes and upgrade guide](V0.9.0-RELEASE-NOTES.md)
- [v0.9.0 validation](V0.9.0-VALIDATION.md)

Historical release evidence:

- [v0.8.0 release notes](V0.8.0-RELEASE-NOTES.md)
- [v0.8.0 validation](V0.8.0-VALIDATION.md)

- [v0.7.1 release notes](V0.7.1-RELEASE-NOTES.md)
- [v0.7.1 validation](V0.7.1-VALIDATION.md)

Versioned files such as `V0.8.0-RELEASE-NOTES.md` and `V0.8.0-VALIDATION.md` are immutable evidence for a specific release. They may contain version-specific counts or platform claims that should not be copied forward without re-validation.

## Internal development material

Dated acceptance reports preserve their measured source, configuration and limits: [Batch plugin/Tunnel](development/NATIVE-READ-BATCH-LIVE-ACCEPTANCE-2026-10-28.md), [real LSP providers](development/REAL-LSP-PROVIDER-ACCEPTANCE-2026-10-26.md), [persistent LSP efficiency](development/FREE-PERSISTENT-LSP-EFFICIENCY-2026-10-26.md) and [profile evaluation](development/PROFILE-MODEL-EVALUATION-2026-10-26.md). The versioned validation record owns current release status. Older tracked roadmap snapshots are historical material, not current activation authority.

Local planning directories such as `docs/roadmap/` and `docs/superpowers/` remain ignored by default. The v0.8 master plan is kept only in a local directory outside the checkout, outside all checkouts and release packages. The [contributor contract](development/contributor-contract.md) contains a brief resumable handoff; do not recreate a repository copy of the master plan.
