# Long-duration recovery verification

The duration harness exercises repeated synthetic workflows, known failures, uncertain-effect reconciliation, real MCP runtime restarts, durable jobs and bounded history. It runs only in dedicated disposable state from a clean Git checkout. It is not a full tunnel/browser/desktop uptime test.

```sh
python -m scripts.duration_soak --root .agent_state/soak-72h --duration-sec 259200 --interval-sec 60
```

Use a new empty directory for a new run. The append-only JSONL report records the exact source SHA, target, sessions, cycle starts, completed cycles and 1h/24h/72h milestones. A completed footer and actual elapsed seconds are required for a passing duration claim.

If the host or runner stops *between* cycles, explicitly resume the same source, root, duration and interval:

```sh
python -m scripts.duration_soak --root .agent_state/soak-72h --duration-sec 259200 --interval-sec 60 --resume
```

Schema 2 checks the journal sequence, integrity and last recorded retained counts, and refuses a partial/unrecorded cycle or changed source. It excludes time after the last completed cycle and time between process sessions; the report marks resumed results as cumulative, not continuous. RSS growth is measured separately within each session and the maximum retained; it does not prove a continuous memory bound across restarts. Do not edit the journal to manufacture a pass or resume old schema-1 reports. If a cycle is incomplete, preserve the directory, inspect it and start a fresh test if appropriate. Runtime fault-injection tests separately exercise actual owner termination and reconciliation.

A manually triggered hosted one-hour GitHub workflow (or the `soak-1h` label on a same-repository PR) retains the raw journal artifact. For 24/72h, use a dedicated stable Windows or Linux host; ordinary hosted GitHub jobs have a shorter execution limit. Neither the workflow nor a running local PID is evidence of completion.


## Observed interruption/resume

On source 390223d53ee14012b02757c5983233bfa76c18da, a test runner killed its owned soak process after cycle 1, then resumed the same directory. It completed a 40-second target at 52.125 seconds of cumulative recorded session time: 3 cycles, 90 workflow fixtures, 24 successful jobs, 6 MCP restarts, two sessions, zero recorded leaked leases/orphans. The [raw JSONL](../benchmarks/evidence/2026-12-07-390223d/duration-resume.jsonl) marks continuous=false. This is a short interruption acceptance, not a long-duration pass.
