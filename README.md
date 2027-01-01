# ComputerPilot MCP

**Give your AI agent a computer it can work with, not just a terminal it can type into.**

ComputerPilot MCP connects compatible AI clients to structured local tools for software development and everyday automation. Inspect a repository, make a guarded edit, test it, operate a browser, update a document, or submit a long-running job and inspect its recorded outcome. Windows and Linux are supported release targets; native desktop UI Automation is Windows-only.

[![Release](https://img.shields.io/github/v/release/dibbed/computerpilot-mcp)](https://github.com/dibbed/computerpilot-mcp/releases/latest)
[![CI](https://github.com/dibbed/computerpilot-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/dibbed/computerpilot-mcp/actions/workflows/ci.yml)
[![Platform validation](https://github.com/dibbed/computerpilot-mcp/actions/workflows/platform-validation.yml/badge.svg)](https://github.com/dibbed/computerpilot-mcp/actions/workflows/platform-validation.yml)
[![MCPB clean installation](https://github.com/dibbed/computerpilot-mcp/actions/workflows/mcpb-validation.yml/badge.svg)](https://github.com/dibbed/computerpilot-mcp/actions/workflows/mcpb-validation.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

[Install from GitHub MCP Registry](https://github.com/mcp/io.github.dibbed/computerpilot-mcp) · [Get started locally](docs/installation.md) · [Run the demos](docs/examples/product-demo.md) · [Benchmarks](docs/development/MATURITY-VALIDATION-2026-12-07.md) · [Downloads](https://github.com/dibbed/computerpilot-mcp/releases/latest) · [Glama directory listing](https://glama.ai/mcp/servers/dibbed/computerpilot-mcp)

![ComputerPilot product capability overview (diagram, not a screenshot)](docs/media/product-overview.svg)

[Explore use cases](docs/START_HERE.md) · [Compare the design with other MCP tools](docs/COMPARISON.md) · [Platform capabilities](docs/platform-support.md)

**Try without a tunnel or private files.** Start local HTTP in the observer profile, then run the included read-only example against the synthetic fixture. See the [walkthrough](docs/examples/read-only-demo.md). The observer profile limits the tool catalog; it is not a filesystem sandbox or a confidentiality boundary.

## What can I do with it?

| Want to… | Try |
| --- | --- |
| Fix a bug and verify the change | Read source, apply an exact edit, inspect the diff and run tests. |
| Automate a browser task | Open a page, fill a form, click and extract the result with Playwright. |
| Update a document | Read or edit DOCX/XLSX with explicit operation contracts. |
| Run a task that outlives a request | Submit a durable job, reconnect, inspect status and collect output. |
| Recover after an interruption | Inspect recorded state and reconcile uncertain effects instead of replaying blindly. |

The [executable demos](docs/examples/product-demo.md) use synthetic files and a local test webpage, not a private account or a staged screenshot. Coding, browser, Word and durable-job round trips have been observed on Windows. An owned Windows UIA window-discovery demo also passed; comprehensive native desktop acceptance remains separate.

## See it working

![Real Chromium walkthrough using the v0.11.0 release and a synthetic local fixture](docs/media/browser-walkthrough-v0.11.0.gif)

[Reproduce the released-build check and browser capture](docs/examples/product-demo.md#released-v0110-independent-local-reproduction-2026-12-08).

Try the included real-server demos with generated fixtures:

```sh
python -m scripts.product_demo --browser --output .agent_state/demo-report.json
```

Install runtime and optional browser dependencies first. On Windows, add `--desktop` to test native window discovery. The demo asserts the actual output of each operation; the JSON report distinguishes passes, failures and skipped features. [Demo instructions](docs/examples/product-demo.md) · [Windows performance samples](docs/benchmarks/evidence/2026-12-07-dcd20ec/) · [Linux WSL2 samples](docs/benchmarks/evidence/2026-12-07-69bd5bc/linux-wsl2-benchmark.json)

## Why this project exists

ComputerPilot brings development and everyday computer automation into one MCP runtime. Its design emphasizes typed tool calls, explicit cooperative resource coordination, bounded output and recorded job outcomes. Durable work can be inspected after a client disconnects; uncertain effects are reconciled rather than blindly replayed. These are execution-correctness controls, not security isolation.

- **Software development:** inspect code, edit with explicit contracts, review diffs and run tests.
- **Computer use:** inspect authorized browser pages and Windows accessibility trees, interact with applications and work with documents.
- **Automation:** coordinate long-running local tasks, collect outputs and inspect cancellation or recovery status.

Use a focused tool server when you only need one domain. In a narrow 1 KiB stdio file-read benchmark, the reference MCP Filesystem server was faster and lighter. ComputerPilot's value proposition is combining development and automation domains with recorded execution and recovery, not winning every microbenchmark. See [measured evidence](docs/development/MATURITY-VALIDATION-2026-12-07.md) and [design trade-offs](docs/COMPARISON.md).

The general computer-use objective is application-independent: Telegram Desktop and ChatGPT Desktop are examples, not required integrations or accounts. Actual support depends on the application's exposed controls, platform capabilities, reviewed permissions and verified effects. See the [Stable computer-use acceptance scope](docs/development/INTERACTION-V012-STABLE-SCOPE.md).

## Capabilities

| Domain | Examples |
| --- | --- |
| Development | File search and guarded edits, Git, Python AST, LSP, tests and diagnostics |
| Processes | Terminal, process inspection, cancellable commands and durable jobs |
| Browser and desktop | Semantic Playwright actions, screenshots; Windows UI Automation |
| Documents | XLSX, DOCX and PDF inspection and supported edits or creation |
| Reliability | Workflow checkpoints, mutation journal, reconciliation and bounded retention |
| Integration | Tool profiles, advisory routing, configured external MCP providers and Secure Tunnel |

## Quick start

Python 3.11+ and Git are required. Windows and Linux are supported release targets. macOS is not a supported release target.

```powershell
git clone https://github.com/dibbed/computerpilot-mcp.git
cd computerpilot-mcp
$env:MCP_START_MODE = "local-http"
$env:MCP_TOOL_PROFILE = "observer"
$env:MCP_EXTENSIONS_ENABLED = "0"
.\START_MCP.bat
```

On Linux:

```sh
git clone https://github.com/dibbed/computerpilot-mcp.git
cd computerpilot-mcp
MCP_START_MODE=local-http MCP_TOOL_PROFILE=observer MCP_EXTENSIONS_ENABLED=0 ./start_mcp.sh
```

Connect a compatible MCP client (see [Codex, Claude Code and Cursor setup](docs/client-integration.md)) to `http://127.0.0.1:8765/mcp`. The local control panel is at `http://127.0.0.1:8766/`. Local HTTP mode requires no tunnel credentials. In another terminal, with the launcher-created environment, run:

```powershell
.\.venv\Scripts\python.exe -m scripts.read_only_demo
```

On Linux use `.venv/bin/python -m scripts.read_only_demo`. The example verifies a bounded read of the included public fixture. For additional capabilities, stop the demo instance and choose the appropriate [tool profile](docs/tooling.md#profiles); the default full profile grants broad account-level access. For browser dependencies, LSP, remote access and release archives, use the [installation guide](docs/installation.md).

## Example development workflow

1. Inspect a project with `project_summary` and `git_status`.
2. Read the affected source with `read_file` or `code_context`.
3. Apply a bounded edit with `replace_exact` or `apply_patch`.
4. Check the diff and run `verify_changes` or the project's test runner.
5. For a longer task, use `submit_job`, then collect its actual terminal status and output.

Try the [read-only MCP demo](docs/examples/read-only-demo.md) with a synthetic file. The development workflow above requires the appropriate tool profile and optional platform dependencies. See [tooling](docs/tooling.md) for request semantics and [engineering decisions](docs/engineering-decisions.md) for the reasoning behind the design.

## Architecture

```mermaid
flowchart LR
    Client["MCP client"] --> Runtime["ComputerPilot runtime"]
    Runtime --> Registry["Typed tool registry"]
    Registry --> Native["Files · Git · processes · browser"]
    Registry --> Jobs["Jobs · workflows · recovery"]
    Jobs --> State["Durable local state"]
    Runtime --> Supervisor["Supervisor · health · control panel"]
```

The router recommends routes; typed tools validate and execute them under the selected access profile. Uncertain effects require reconciliation rather than blind replay. See [architecture](docs/architecture.md).

## Security

This is a full-capability local runtime, **not a sandbox**. A connected client may exercise the server account's permissions. Bind local endpoints to loopback, protect tunnel credentials, and review destructive actions. External providers run with local account permissions even when their environment is filtered.

Read [SECURITY.md](SECURITY.md) before remote use. The optional direct HTTP bearer mode provides per-client tool grants, not isolation between OS users or Secure Tunnel clients.

## Validation and releases

Run the startup catalog check in the project virtual environment:

```sh
python main.py --check
python -m pytest
python -m ruff check .
python -m mypy core tools scripts tests
```

The [v0.11.0 source release notes](docs/V0.11.0-RELEASE-NOTES.md), [v0.10.1 release notes](docs/V0.10.1-RELEASE-NOTES.md), [v0.10.0 release notes](docs/V0.10.0-RELEASE-NOTES.md), historical [v0.9.0 release notes](docs/V0.9.0-RELEASE-NOTES.md), [validation record](docs/V0.9.0-VALIDATION.md) and [cross-platform hardening report](docs/CROSS-PLATFORM-RUNTIME-HARDENING-REPORT.md) distinguish source changes, release scope and measured evidence. Exact-SHA CI results, platform-specific skips and test scope belong in those reports, not a universal test-count badge. See [GitHub Releases](https://github.com/dibbed/computerpilot-mcp/releases) for published artifacts; source version and published release may differ. The live CI badges report actual workflow status and are not replaced by static claims.

## Documentation

[Start here](docs/START_HERE.md) · [Installation](docs/installation.md) · [Client setup](docs/client-integration.md) · [Executable demos](docs/examples/product-demo.md) · [Comparison](docs/COMPARISON.md) · [Architecture](docs/architecture.md) · [Tooling](docs/tooling.md) · [Configuration](docs/configuration.md) · [Platform support](docs/platform-support.md) · [Troubleshooting](docs/troubleshooting.md) · [Documentation index](docs/README.md) · [Contributing](CONTRIBUTING.md)

Licensed under [Apache-2.0](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) and [binary provenance](BINARY_PROVENANCE.md).

## Release status

The v0.12.0 Cross-Platform Preview was published on GitHub and PyPI on December 13, 2026. The v0.12.1 patch adds an experimental native audio delivery probe; see the [release notes](docs/V0.12.1-RELEASE-NOTES.md) and [validation record](docs/V0.12.1-VALIDATION.md). Publication of v0.12.1 remains subject to the guarded release workflow. The probe tests transport support, not model hearing or arbitrary media analysis.

## PyPI distribution

The Python wheel and source distribution (Python 3.11+) are published through Trusted Publishing. The installed stdio CLI has explicit state-directory configuration and defaults to the observer profile. Install with `python -m pip install computerpilot-mcp`; new versions remain subject to release validation. See [distribution scope and installation instructions](docs/PYPI.md).

## Maintainer

Maintained by **Ali Khalili (Dibbed / ItsDibbed)**.

- [Official website and profile](https://dibbed.github.io/about/)
- [GitHub profile](https://github.com/dibbed)
- [LinkedIn](https://www.linkedin.com/in/itsdibbed/)
- [Telegram](https://t.me/dibbed)
