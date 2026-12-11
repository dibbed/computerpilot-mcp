# v0.12.0-rc.1 validation follow-up

Date: 2026-12-11. RC only. No stable publication or live runtime upgrade.

## Exact candidate evidence

- PR #133, release/v0.12.0-rc.1, candidate b69d85624fcf0c17d22c1e3ae76885e652c02850 (test typing correction from bf8e3b7). Main base 83d670475dcca1737b6cfe19594eeb9ed120e096.
- Local Windows/Python 3.12.8 build/clean installation job 496e162a8b334deb9261f30d0c5436ba exited 0. Source-only archives for Windows amd64 and Linux amd64/arm64; PyPI wheel/sdist Twine strict passed, MCPB extracted clean UV cache/locked sync passed. Both distributions: observer 9, full 157, full-preview 165; exact runtime 0.12.0-rc.1 and Python package 0.12.0rc1. Wheel job idempotency and synthetic read verified. Wheel SHA256 7314099cd044e7b194bc88d30a9f02096d99e1c0ae88acedeaf199e273a5de9b; MCPB SHA256 69e5df9242e3032496427437f87170d0506f039d3bc806ca904bfdb36444b6c5. These are local candidate files, not publicly downloaded or native release artifacts.
- Formal headless job ba75bdae020a4801b30ab79728c6fafd exited 0: exact b69d856, source unchanged, 26/60 cases and 78/78 executed trials per backend, 34 cases blocked, formal_release_ready=false. Python formal-report SHA256 1e0e24d4e1fe520f02c071993fff25bd30727877c463fdcd3c3b5ba5e86fe8ae; Rust 4769f13d12d0f761d43d2e76f29ca3996ae4f784e72a087f0261797363faf2fc.
- Direct stdio probe of the exact extracted wheel and MCPB (with the validated Python interpreter): eight catalog tools present, interaction_open returned interaction_owner_required, active_browser_sessions=0 before/after on both. Installed stdio opt-in is catalog-only, not an authenticated interaction transport. Corrected help, release notes, PyPI guide, MCPB manifest and installed smoke checks. No change to owner, approval or transport authority. Actual execution uses the separate authenticated loopback source/archive runtime.

## Dedicated Windows qualification (historical bf8e3b7)

Run 48818128946: Explorer Python/Rust each passed three distinct fixture tests without skips/errors; downloaded report SHA256 Python a5a5932be13764c52555100a3209aeffeaec6c87e90742f79e9f89dc225bec31, Rust 2b3b7ed6bcdc27c78a690ee3802966d7e31d85e9c652d79d23382e04dce76bf3. Both reports explicitly formal_acceptance=false. Independent SetValue trials passed three per backend, but foreground suite failed in both workers before worker.log, receipt exit_code=1/reason=RuntimeError. The parent runner integrity RID was 12288; the exact worker failure boundary was not recorded. Do not infer the worker integrity or weaken medium-integrity/default-desktop/session requirements. New diagnostics distinguish integrity/session mismatch and source/fixture launch stage; tests verify denial remains before launch. The two one-hour soak jobs were still running at this checkpoint; 24/72-hour soak, external accounts, pinned live model and independent human review are not certified.

## Repeated main Linux ARM64 failure: publication blocker

Native run 48814971275, exact main 83d6704, attempts 1 and 2: Windows AMD64/Linux AMD64 succeeded, Linux ARM64 failed the same two tests (3837 passed, 318 skipped, 2 failed per attempt). The bounded same-SHA retry was exhausted; no blind third retry. JUnit SHA256 attempt 1 cd3ae8dad288946d66f0a28bbc3f8c82a1feff0a8a898a4c2a82862fbe38372c; attempt 2 7317290796955c89eaae7bb08c978816e0573a32e49be4bad0c2f9536d24b189.

- tests/test_terminal_platform.py::test_direct_terminal_can_run_alongside_independent_job[run_powershell]: total test times 3.481s / 3.711s. First result had exit_code=0, capture_complete=true, ok=false. Current run_bounded derives ok from exit code, capture completeness and not timed_out. This is consistent with the fixed 3s success-case deadline being exceeded; do not reinterpret a late success as timely or loosen runtime semantics.
- tests/test_perf_benchmark.py::test_exec_cost_real_sdk_paths_are_equivalent_and_isolated: total test times 17.547s / 17.428s. This is much shorter than the 336s outer budget, but original assertion discarded the report and child diagnostics. A child case failure is indicated; exact inner workload/cause remains unknown.
- RC b69d856 native ARM64 run 48819392655 passed these tests (25.630s benchmark, 3.517s complete terminal test), on the same runner image 20261207.207.1. This does not certify main or establish a deterministic fix. New test-only diagnostics retain bounded timeout/exit/capture/duration metadata and synthetic child stderr tail; no timeout, test oracle or gate weakened.
- Local regression checks: 79 passed, 2 skipped for distribution/auth/packaging scope; 10 passed for foreground guard and the two failing test families on Windows; Ruff and full mypy (558 files) passed. Local Windows evidence cannot reproduce ARM64 runner timing.

## Next gate

Do not merge PR #133 or publish until the repeated main ARM64 failure has a diagnosed, independently verified resolution and required exact-head/base gates pass. Treat newly added diagnostics as evidence improvements, not a fix. Rebuild and revalidate the final candidate after any correction. Public GitHub/PyPI/Registry latest were v0.11.0 during verification; no RC tag or publication had been observed. Preserve existing live runtime and unrelated local changes.
