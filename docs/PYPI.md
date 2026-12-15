# PyPI distribution

Project: computerpilot-mcp. The v0.12.0 Cross-Platform Preview was published on PyPI on December 13, 2026; v0.12.1 adds the experimental audio delivery probe, subject to release validation. The existing source and GitHub release launchers have not been replaced by the installed distribution.

## Installation

    python -m pip install computerpilot-mcp

Python 3.11+ on Windows and Linux. Browser support is optional: install computerpilot-mcp[browser] and run python -m playwright install chromium. Native Windows UIA is optional: install computerpilot-mcp[windows] on Windows. The wheel deliberately does not bundle Rust accelerators, tunnel binaries, supervisor launchers, browser executables, user data or secrets. Native desktop is Windows only; macOS is not an accepted wheel platform.

The installed CLI requires an explicit dedicated absolute state directory. Use a new directory outside the installation and any existing runtime, for example:

    computerpilot-mcp --state-dir /absolute/path/to/new-computerpilot-state --check
    computerpilot-mcp --state-dir /absolute/path/to/new-computerpilot-state

The default observer profile is intentionally restricted but is not a filesystem sandbox. To enable the full trusted OS-account tool catalogue, explicitly add --profile full. Only use it with trusted clients. The package uses split state and stdio, does not inherit managed runtime environment variables, and disables external extensions. It is not a multi-tenant isolation boundary. In v0.12.0-rc.1, the explicit full-profile `--interaction-preview` option exposes the catalog for inspection only; stdio interaction calls fail closed without an authenticated HTTP owner. Actual interaction evaluation requires the separate authenticated loopback source/archive runtime described in the [RC release notes](V0.12.0-rc.1-RELEASE-NOTES.md).

## Build and verification

From a clean repository checkout, with UV available (version 0.13.13 used in CI):

    python -m scripts.stage_pypi --ref HEAD --version 0.11.0 --output .agent_state/pypi-source
    uv build --out-dir dist/pypi .agent_state/pypi-source
    python -m twine check --strict dist/pypi/*
    python -m scripts.verify_pypi --wheel dist/pypi/computerpilot_mcp-0.11.0-py3-none-any.whl --output .agent_state/pypi-verification.json

Use the version in the exact source commit, not a hardcoded example, for releases. Staging uses a Git archive and an explicit allowlist, packages the runtime under computerpilot_mcp/, and records the source commit. The separate distribution metadata enforces Python >=3.11 and Pillow >=13; the source checkout and MCPB use the same floor. A fresh pip installation resolves dependency ranges rather than the repository UV lock, so the exact installed dependency versions can differ.

## Trusted Publishing

The configured trusted publisher is dibbed/computerpilot-mcp, release.yml, environment pypi. The GitHub environment is restricted to the main branch. The release workflow checks the release commit and same-SHA validation workflows, builds and validates artifacts without OIDC permission, then the separate publish-pypi job downloads the artifacts and uses the official PyPA action with id-token: write. No PyPI API token is needed. A pending publisher becomes a project only after the first successful upload. Do not mark the package as published until the PyPI API confirms the release and artifact hashes.

Each new version remains subject to its release gates. Build success is not a claim of independent security review, hosted-tunnel isolation, or 24/72-hour soak acceptance.

## Verified candidate evidence

Windows/Python 3.12.8: clean wheel installation, 9 observer and 157 full tools, real stdio synthetic read, durable exclusive-create job, duplicate submission returned the same job, output retrieved. [Raw verification](security/evidence/2026-12-07/pypi-wheel-windows.json).

Ubuntu 22.04 WSL2/Python 3.12.16: installed the exact same wheel (matching SHA-256), 9 observer and 142 full tools, real stdio synthetic read, durable exclusive-create job, idempotency and job output verified. Twine 7.0.0 strict check passed for both wheel and source distribution. [Raw Linux verification](security/evidence/2026-12-07/pypi-wheel-linux-wsl2.json). Native Linux hosts and Python 3.11 matrix still require hosted acceptance.
