# R26 foreground privilege qualification and resource evidence

Base: 591ffa4c997c6ea4eeb81e76c84be9cc03e659d3. No release approval.

## Verified historical CI and raw evidence

- Standard CI 48470696291: all four Windows/Linux Python 3.11/3.12 jobs passed.
- Native Acceptance 48470696158: Windows amd64 and Linux amd64/arm64 all passed.
- Dedicated qualification 48470720442: Explorer passed 3/3 in each backend; SetValue regression passed 3/3 in each backend. Both one-hour soaks passed with 200 independently verified workload cycles and 800 verified actions each, zero remaining new child generations. The original clean source and manifest digest were independently checked by the validator.
- Both foreground jobs failed qualification solely because all 24 cases per backend were skipped: 12 integrity, 6 switch-scope, 3 pointer input-scope, 3 drag input-scope. No positive physical-effect evidence. These are safe refusals, not 48 effect successes or 48 wrong-target dispatches. Runner actual integrity RID was not recorded in the historical artifacts; elevated runner is a hypothesis, not a confirmed value.
- One-hour Python evidence SHA256 24bba01efc6475b1ea203400ef5c56939c1561f76e86b3223663214459a1d02f; Rust 30510e0f90f685ada9b2e1b46691fe8a57c8fc62bef0a86f6a8c1650230a54bd. Max heartbeat gap 10.032 s each. Peak sampled tree RSS 469204992/442286080 bytes, Python/Rust. Post-cycle RSS slopes -32971417/-28760705 bytes/hour. Post-cycle handles +1.264/+29.326 per hour, respectively; the latter remains an investigation item, not proof of a leak. The historical data do not identify which process grew. CPU samples exclude exited children and are not comparable total task CPU.
- Original qualification run 48464552216 also reports both one-hour jobs successful, but this checkpoint's raw evidence inspection is for 48470720442.

## Changes

- Hosted foreground lane uses ordinary medium-integrity session directly, or requests a temporary least-privilege interactive task under the existing runner account through Windows Task Scheduler. Actual token/session are rechecked before any physical fixture. No UAC changes, new account, permission escalation, credential storage, focus workaround, or relaxation of existing medium-integrity guard. Windows documentation: https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-runlevel-principaltype-element . Limited RunLevel is ignored when UAC is disabled or with certain system/admin identities; this can legitimately leave the hosted qualification blocked. The CI-specific task is registered with create-only flags, finite deadline and cleanup. The scheduler worker accepts only fixed fixture configuration and source identity, not arbitrary commands. The real scheduler path is not yet validated. No scheduler task registered on the user's machine.
- Targeted interaction-foreground label selects only the two foreground jobs. Full interaction-qualification still selects all six lanes.
- New resource evidence schema 2 records root RSS, handles, and CPU separately from the aggregate tree; computes post-cycle and post-warmup slopes. Validator requires all schema-2 fields and rejects inconsistent split measurements. Original schema-1 evidence remains verifiable. This is diagnostic instrumentation, not a claimed memory-leak fix.

## Verification

Final local non-GUI job 91c33029b20b466b8c327aea57ab6646: 64 passed per forced backend, no skips; Ruff pass; Mypy 547 source files, Linux-targeted 4 files, complexity 0 regressions, embedded Python parses. Both real historical soak journals revalidated with original 3600-second/800-action results. An earlier static run found a tuple type annotation mismatch; fixed and rerun. GitHub connector was unavailable; GH CLI provided actual jobs and artifacts. No local physical or visual fixture launched.

## Remaining

Exact final SHA standard/native CI and full qualification; actual medium-integrity foreground environment; 24/72-hour uninterrupted dedicated-host soak (hosted job lifetime is not enough); handle growth attribution and leak/stress gate; formal 60x3 acceptance remains unrecorded; real authorized Telegram/ChatGPT; vision holdout/DPI/multi-monitor; context and per-kernel performance gates, independent review, final release. See R25 for full gate inventory. No main merge, live restart, version publication, or personal account access.
