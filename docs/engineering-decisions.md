# Engineering decisions

The following describes design trade-offs evident in the implementation and documented contracts.

| Decision | Benefit and cost |
| --- | --- |
| Typed operations rather than shell-only automation | Inputs and outputs can be validated and bounded; individual tools require explicit contracts and tests. |
| Advisory router rather than autonomous dispatcher | Routing remains explainable without silently granting authority. Actual tools must enforce permissions and mutation guards. |
| Durable jobs and workflow checkpoints | Long work can be observed across request boundaries; persistence adds migration, cancellation and retention obligations. |
| Explicit uncertain-operation reconciliation | Avoids repeating potentially completed side effects; inconclusive outcomes require evidence or operator review. |
| Capability-gated platform adapters | Portable core remains usable without Windows-only APIs; platform-specific acceptance is still required. |
| Optional external providers | Extends functionality without making native operation depend on third parties; provider lifecycle and trust must be constrained. |

See [architecture](architecture.md), [tooling](tooling.md), [security](../SECURITY.md) and [testing standards](development/TESTING-STANDARDS.md). The [hardening report](CROSS-PLATFORM-RUNTIME-HARDENING-REPORT.md) contains measured outcomes and limitations.

Review changes by recording the problem, alternatives actually considered, ownership and recovery impact, exact tests and unresolved risks. Do not infer authorship or report historical benchmarks as newly executed.
