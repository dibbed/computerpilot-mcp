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
