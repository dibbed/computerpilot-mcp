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


## Second follow-up: identity and WinRT boundary isolation

Exact b13e22e local formal io-diagnostic: Python 12/12, Rust 12/12; all independent evidence hashes checked. Report SHA256 Python 9ada6f863646e2850e897da0156a3228a8f175ce2b11350cea4fa6504616a9d7, Rust bd0e829d7892a5505a40d969390a9541c5a8397253187be50ff75db2e49c60d1.

Hosted run 48955672669 still failed: baseline 6/12 and reduced worker 3/12 per backend. Every reduced-token Notepad save now reports not_dispatched with interaction_save_preflight_identity_failed, and its independent file oracle confirms the original bytes. This fixes the misleading uncertainty classification but not the hosted identity-read failure. OCR stage reports show browser-canvas stopped at input and desktop-visual at initialize in both partitions. Neither reaches recognize.

Refined identity diagnostics preserve the complete existing process, command-line, executable, path and HWND checks, with fixed stage and bounded numeric Win32 errors. Four injected native-read failures now identify the exact boundary without printing exception text. Additional OCR markers split initialization and input into type loading, reflection, stream, writer, store and flush. No authorization bypass, timeout extension, alternative save dispatch or default apartment change.

A synthetic OCR comparison uses the same fixed PNG, 15-second budget and native process ownership for fresh STA/MTA workers in ABBA order. Local timings were STA 0.593s, MTA 0.344s, MTA 0.328s, STA 0.344s; all four recognized exactly one match. This does not establish that MTA fixes the hosted problem. A hosted diagnostic step records the same comparison before the existing formal-io matrix. Probe output is not acceptance evidence.

Local changed-source native suite: Python 23/23, Rust 23/23, no skips. Guard/deadline group 19/19, Ruff, mypy and complexity budget passed. Existing pytest cache_dir configuration warning remains. No host configuration or production runtime was changed.

Review of raw 964ef7a soak samples by 50-cycle quarters: final quarter root RSS slopes +6.63 MB/hour Python and +6.43 MB/hour Rust; handle slopes +5.67/hour and +12.00/hour. Root threads were approximately flat in the final quarter. These shorter window slopes differ from the full post-warmup estimates and still do not prove a plateau. Separate browser and desktop workloads before attributing growth to a particular subsystem.


## Third follow-up: Win32 image path and managed OCR stream

Hosted d446a3e run 48957361596: Python baseline 6/12, reduced worker 3/12. Each reduced-worker Notepad save failed at interaction_save_identity_process_exe_win3 before dispatch, with unchanged independent file bytes. Rust's apartment diagnostic exceeded the outer 100-second probe timeout before collecting its full matrix. Both COM apartments showed timeouts at native stream construction; changing apartment alone is not a supported fix.

The direct Win32 QueryFullProcessImageNameW API returns a Win32 path using PROCESS_QUERY_LIMITED_INFORMATION (0x1000), avoiding psutil's native-device-path conversion. The replacement still resolves the path strictly and checks the exact system executable, command line, HWND and process creation time, including a fresh creation-time read after the image query. No fallback to a weaker identity, new permission or approval bypass. Hosted confirmation remains required because the preceding failure code could also involve strict path resolution. Reference: https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew.

Compared public implementations: PowerToys AdvancedPaste OcrHelpers uses SoftwareBitmap and WinRT recognition; PsOCRCapture uses the managed WindowsRuntimeStreamExtensions.AsRandomAccessStream adapter. Official adapter reference: https://learn.microsoft.com/en-us/dotnet/api/system.io.windowsruntimestreamextensions.asrandomaccessstream?view=netframework-4.8 . The synthetic comparison retains STA, the existing worker, native job ownership, decoder, output matching and 15-second deadline. WinRT/managed/managed/WinRT local times 0.375/0.375/0.344/0.344s; four exact matches, no truncation. No production OCR implementation change. The outer hosted experiment timeout is 180s so cleanup overhead can be recorded; this is not an increase to any individual action or OCR budget.

Local new regression: both native image tests failed before implementation, then 13/13 guard tests passed. Real native suite 25/25 per backend, zero failures or skips; Ruff, mypy and complexity budget passed. Existing pytest cache_dir configuration warning remains.

Separate short resource diagnostic on d446a3e: Browser completed 20 cycles, root handles 263 at cycles 5/10/15/20, 255 after shutdown, no remaining child generations. Desktop diagnostic stopped at cycle 5 after a click precondition was already true and the independent synthetic file matched. The engine correctly rejected dispatch (interaction_expectation_already_true); the source of the preceding effect is not established. Do not retry or credit the failed run as successful. A separate non-activating owned fixture diagnostic on the changed worktree (source used for this commit) completed all 20 new cycles with exactly one recorded click each, no remaining child generations. Root handles at cycles 5/10/15/20 were 262/272/272/274; after GC and shutdown they remained 274. Root RSS was 79,126,528 bytes at cycle 5 and 79,953,920 at cycle 20. This isolates short-term resource growth to the desktop diagnostic but does not establish a leak or prove that focus caused the earlier effect. The modified fixture and results are local diagnostic evidence, not formal soak or exact-clean-SHA qualification. No personal window contents or external application accounts were involved.

Sources for architectural comparison, not vendored implementations:
- https://github.com/microsoft/PowerToys/blob/main/src/modules/AdvancedPaste/AdvancedPaste/Helpers/OcrHelpers.cs
- https://github.com/daijro/PsOCRCapture/blob/main/PsOCRCapture.ps1
- https://github.com/FlaUI/FlaUI
- https://github.com/pywinauto/pywinauto


## Fourth follow-up: compiled WinRT and resource attribution

Exact 422835e hosted formal-io run 48959526630: Python and Rust each passed 6/12 in both baseline and reduced-token partitions. Downloaded all four formal reports; checked the source and all trial evidence hashes. All twelve Notepad saves verified, including all six previously failing reduced-token cases, and independent file oracles match the approved bytes. Report SHA256s (Python reduced/baseline, Rust reduced/baseline): 65c5839b97480a41a55eecea0078edf03a31db89c96bd2504d82aa793bd84d86, dd583150a119760b2fac016a210d24de6ebfd94001b05f9ae10d302b8f5f56a5, ed98f02ed14e2e658d8ee748080acb04350d36c26b52a38bd54f5158bbe226d5, 1a01769625ba09ae0c0aec7d623c31c378766cd30c0435ddf5473932f022bf46. The direct Win32 image-path change resolved the observed Save failure in this matrix.

OCR still failed in all 24 formal trials. All eight hosted stream comparison trials failed too, both managed and original stream construction. Do not select either as a fix based on local timings.

A compiled C# diagnostic fixture now directly calls WinRT BitmapDecoder and OcrEngine with the same synthetic PNG, language, exact text match and 15-second execution budget, bypassing PowerShell and reflected AsTask selection. It uses the installed Windows SDK/.NET Framework compiler, a temporary executable in an explicit output directory, native Job Object ownership, no network and no real UI capture. Initial local compile needed the existing System.Runtime reference; no additional SDK was installed. Three initial executions matched; the committed probe implementation then matched in 0.703/0.672/0.656 seconds including cleanup. The probe is only a count/text diagnostic, not validation of the production OCR geometry or all Visual actions. Its hosted result must be observed before any runtime provider selection. The hosted diagnostic steps are separately marked continue-on-error so a failed synthetic probe does not prevent the actual formal matrix; formal failures remain failures.

Resource attribution at exact clean 422835e on the local PC, separate fresh processes:
- 40 native-owned short process launches and 40 read-only UIA workers: handles 196 initially, 198 at every sampled cycle 5 through 40; no surviving owned children, no retained Popen/OwnedProcess/WindowsJob objects.
- 100 managed resource claim reserve/release iterations: 189 handles throughout sampled cycles 10-100 after warm-up; zero SQLite connection or WorkflowStore objects in samples. The separate journal harness initially used the wrong keyword-only finish signature; corrected and 100 journal begin/finish iterations completed, 135 handles at every sample.
- 12 fully executed owned non-activating desktop fixture cycles, 24 verified action receipts, exactly one click in each independent event log, no surviving child generations. Handles 263 at first four completed cycles, 262 at cycles 5-8, 260 at 9-10, 262 at 11 and 266 at 12 and shutdown. Sampled Popen, OwnedProcess, WindowsJob and SQLite connections were zero after every cycle; forced GC did not change handle counts. Worker invocations: 12 verify, 24 observe, 24 prepare, 24 dispatch; aggregate handle deltas 0/-1/-13/0 respectively. These deltas are process-wide observations, not proof of causal attribution. Retain the resource plateau and long-soak gates; no runtime leak fix is claimed.

The 422835e Linux CI/native acceptance failed at the newly introduced native image mock: ctypes.WinError/get_last_error are Windows-specific and the mock only installed them after the first invocation. Move both mocks before the first call, preserving both success and error cleanup assertions. Local guard/deadline group 21/21, Ruff, mypy and complexity budget pass; compiled synthetic probe 3/3. Linux rerun required. Existing pytest cache_dir configuration warning remains.


## Fifth follow-up: production compiled WinRT worker

Hosted ec1a5c0 run 48960792805 reproduced the PowerShell failure: all eight original/managed stream probes failed, but all six compiled C# probes succeeded (Python VM 0.343/0.094/0.109s; Rust VM 0.375/0.110/0.094s). All twelve Notepad saves also passed again. This establishes that the compiled implementation can use the same OS OCR capability on these VMs, while the PowerShell implementation cannot. It does not isolate a particular PowerShell internals defect.

The installed OS-only metadata experiment initially failed to compile the SDK-union-based managed-stream/AsTask code against individual system metadata. A direct typed WinRT implementation with InMemoryRandomAccessStream/DataWriter and bounded-parent IAsyncOperation polling compiled using only the Windows System32/WinMetadata files and .NET Framework64 compiler/references already installed on the PC. Three local synthetic trials matched in 0.157/0.141/0.156s excluding compile. No extra SDK or package was installed.

The production WindowsOCR now compiles a fixed embedded C# source into a fresh temporary directory for each call. There is no persistent executable cache, external download, caller-provided source, PowerShell fallback, new approval route or new network dependency. Both compiler and OCR worker run under the existing native process owner, sanitized environment and one absolute deadline. Only the worker gets the already cropped/redacted PNG over stdin. Input bytes, pixel count, word count, text length and JSON bytes are bounded; the existing Python geometry/matching checks still decide candidates, never permission to act. The source ships in a Python module, so source archives, wheel and MCPB do not need a separate binary or SDK. An installed .NET Framework64 compiler and standard WinMetadata are now explicit Windows OCR capability prerequisites; missing prerequisites fail closed. Same-user OS/installation integrity remains a trust boundary. No image is stored on disk. The previous PowerShell comparison remains an explicit diagnostic script, removed from the required workflow preamble; the formal IO cases now exercise the production compiled provider. All formal acceptance thresholds and trial IDs remain unchanged.

New regression initially failed on the old provider. Local final guard/deadline group 25/25, including successful compiled geometry and three compile failure cases (no second worker, temporary directory removed); Ruff, mypy and complexity budget pass. Synthetic production recognition 3/3 with exact box (30,52,278,26) in 0.375/0.359/0.359s including compilation. Real browser grounding, masking and safety plus regression suite 26/26 per backend, no failures or skips. Earlier holdout group 25 passed/10 skipped before the three extra negative cases were added. Local desktop production and hosted exact-source validation still required; do not claim stable yet.

The prior full non-foreground local matrix and dedicated hosted qualification were started at ec1a5c0 before this runtime change. They remain historical evidence at their own SHA and are not overwritten or combined with the new candidate. The new implementation was developed in a separate worktree so the running local matrix retained an immutable checkout.
