# R30: native IO failure investigation

This is diagnostic evidence, not release certification. No runtime permission, deadline, digest or safety guard has been relaxed.

## Observations

- Source 8d439ee21453791bf5013bb31505e54a60b549fb, hosted formal run 48949196123: Python 141/150, Rust 143/150. Python failed three browser canvas, three Notepad save and three desktop visual trials. Rust failed three browser canvas, three Notepad save and one desktop attach trial. Independent report and trial hashes were checked.
- Source eb25708e2363949ac95c2bb2ad44e5ee865ff71d, hosted generic run 48951283634: 9/9 independent trials per backend, same manifest hash, clean and unchanged source. This is separate partial evidence.
- At eb25708, local standalone Windows OCR on a synthetic 600x180 PNG returned exactly one match three times in 0.516, 0.391 and 0.390 seconds. Native Notepad, browser OCR, desktop OCR and attach smoke tests passed 4/4 per backend.
- At the same exact clean source, targeted local formal-runner reproduction of the four failed case IDs (three independent repetitions each): Python 12/12, Rust 11/12. Both ran at medium integrity (8192). The Rust third Notepad trial verified fill but rejected Save with interaction_save_digest before dispatch. The original fixture file was unchanged; journal recorded a verified ui_set_value and an interaction_rejected terminal result, not a save operation. This is a genuine intermittent correctness limitation, not authorization to retry a potentially dispatched action. The prior hosted uncertain-save failures may have a different cause.

Local targeted report hashes: Python da052e6c7e3f939d8bac868eb96d088a9e7f238813631b4bcb1730076a770d03; Rust 098b228cbe85d5c6cf3a4f014ab6b62780900b6796de419a2695d9b1b0f7c1af. Original reports are retained locally under the isolated qualification evidence directory. No raw private window text or personal account data was collected.

## Controlled next experiment

Dispatch the hosted interaction qualification workflow with scope=formal-io. On each disposable Windows VM, run the exact four-case subset under the existing runner identity and then the verified ordinary medium-integrity worker. Both paths use the same source, backend and fixed owned fixtures. The baseline uses the existing sanitized worker environment; no global physical input or privilege increase is requested. Preserve failures and reports independently; order and machine-load effects are potential confounders. The comparison is diagnostic only and never certifies Stable. The scope requires --allow-partial.

Native Desktop trial evidence now captures the bounded worker error and action verb, retry permission and the synthetic file oracle even when Save fails. The file oracle does not override the receipt verdict. Neither a hash mismatch nor an uncertain outcome may be converted into a pass or trigger automatic dispatch. Further isolate UIA value timing, OS version, token restrictions and file oracle divergence before making a runtime change.

The complete release still requires all existing gates, including the 24/72-hour dedicated soak and independent security review.


## Follow-up controlled comparison

Hosted run 48952950950 (exact 6c24f1c): both backends passed 6/12 in the baseline and 3/12 in the ordinary reduced-token worker. The attach cases passed 12/12 across the four partitions. Both OCR scenarios timed out in all 24 trials. Notepad passed all six baseline saves but failed all six reduced-token saves; each failed file oracle confirmed the original bytes were unchanged, and the worker reported interaction_uia_worker_failed. This isolates an environment-sensitive Save failure, not a confirmed access-denied or WinRT root cause. The local intermittent editor digest failure is a separate observation.

Two guard defects were independently reproduced before fixing: OCR could start a worker after its preparation deadline expired; and Notepad could send Save after its approved editor value changed during preparation. The worker now receives the remaining deadline, rechecks the approved digest at the dispatch barrier, and reports read-only Save preparation failures as not-dispatched with bounded stage codes. Post-admission uncertainty remains conservative; no automatic Save replay or permission escalation was added. OCR errors return only allowlisted worker stage names, never raw stderr. The exact hosted cause is still open pending a new controlled run.

Local changed-source tests: 18 passed / 10 skipped in the guard, deadline and visual holdout group; 19/19 per backend in the native group (guard, deadline, actual browser/desktop OCR, owned classic Notepad and attach). Ruff, mypy and complexity budget passed. The test invocation reported an existing pytest cache_dir configuration warning. These are local results, not final release certification.

The completed historical one-hour run 48947998354 (964ef7a) validated 800 actions per backend over 200 cycles. Post-warmup root handle slopes: Python +39.16/hour, Rust +22.37/hour; root RSS slopes +37.19 and +36.67 MB/hour, respectively. Neither backend proves a resource plateau. Keep the 24/72-hour and independent review gates.
