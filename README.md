# ComputerPilot MCP

Give an AI coding agent a supervised local workspace: inspect code, make guarded edits, run tests, and recover interrupted jobs through MCP. Windows and Linux are supported; macOS source execution is experimental.

[![Release](https://img.shields.io/github/v/release/dibbed/computerpilot-mcp)](https://github.com/dibbed/computerpilot-mcp/releases/latest)
[![CI](https://github.com/dibbed/computerpilot-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/dibbed/computerpilot-mcp/actions/workflows/ci.yml)
[![Platform validation](https://github.com/dibbed/computerpilot-mcp/actions/workflows/platform-validation.yml/badge.svg)](https://github.com/dibbed/computerpilot-mcp/actions/workflows/platform-validation.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

[Get started locally](docs/installation.md) · [Recorded read-only demo](docs/examples/read-only-demo.md) · [Downloads](https://github.com/dibbed/computerpilot-mcp/releases/latest) · [Glama directory listing](https://glama.ai/mcp/servers/dibbed/computerpilot-mcp)

![ComputerPilot project overview card](docs/media/social-preview.png)

**Try without a tunnel or private files.** Start local HTTP, connect a compatible MCP client, then read the included synthetic fixture. The [recorded response](docs/examples/read-only-demo.md) includes actual bounded file-read output. This is not a public remote endpoint.

## Why this project exists

A shell command alone does not provide structured edits, bounded output, reliable cancellation or recovery after an interrupted mutation. ComputerPilot exposes these operations as typed tools, with explicit resource ownership and execution evidence. Agents can inspect, change and verify a project without treating every task as arbitrary shell execution.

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

Python 3.10+ and Git are required. Windows and Linux are supported; macOS is experimental source compatibility only.

```powershell
git clone https://github.com/dibbed/computerpilot-mcp.git
cd computerpilot-mcp
$env:MCP_START_MODE = "local-http"
.\START_MCP.bat
```

On Linux:

```sh
git clone https://github.com/dibbed/computerpilot-mcp.git
cd computerpilot-mcp
MCP_START_MODE=local-http ./start_mcp.sh
```

Connect a compatible MCP client to `http://127.0.0.1:8765/mcp`. The local control panel is at `http://127.0.0.1:8766/`. Local HTTP mode requires no tunnel credentials. For optional browser dependencies, LSP, remote access and release archives, use the [installation guide](docs/installation.md).

## Example workflow

1. Inspect a project with `project_summary` and `git_status`.
2. Read the affected source with `read_file` or `code_context`.
3. Apply a bounded edit with `replace_exact` or `apply_patch`.
4. Check the diff and run `verify_changes` or the project's test runner.
5. For a longer task, use `submit_job`, then collect its actual terminal status and output.

Try the [recorded read-only MCP demo](docs/examples/read-only-demo.md) with a synthetic file. See [tooling](docs/tooling.md) for request semantics and [engineering decisions](docs/engineering-decisions.md) for the reasoning behind the design.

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

The router recommends routes; typed tools authorize and execute them. Uncertain effects require reconciliation rather than blind replay. See [architecture](docs/architecture.md).

## Security

This is a full-capability local runtime, **not a sandbox**. A connected client may exercise the server account's permissions. Bind local endpoints to loopback, protect tunnel credentials, and review destructive actions. External providers run with local account permissions even when their environment is filtered.

Read [SECURITY.md](SECURITY.md) before remote use.

## Validation and releases

Run the startup catalog check in the project virtual environment:

```sh
python main.py --check
python -m pytest
python -m ruff check .
python -m mypy core tools scripts tests
```

The [v0.11.0 release notes](docs/V0.11.0-RELEASE-NOTES.md), [v0.10.1 release notes](docs/V0.10.1-RELEASE-NOTES.md), [v0.10.0 release notes](docs/V0.10.0-RELEASE-NOTES.md), historical [v0.9.0 release notes](docs/V0.9.0-RELEASE-NOTES.md), [validation record](docs/V0.9.0-VALIDATION.md) and [cross-platform hardening report](docs/CROSS-PLATFORM-RUNTIME-HARDENING-REPORT.md) distinguish source changes, release scope and measured evidence. Exact-SHA CI results, platform-specific skips and test scope belong in those reports, not a universal test-count badge. See [GitHub Releases](https://github.com/dibbed/computerpilot-mcp/releases) for published artifacts.

## Documentation

[Installation](docs/installation.md) · [Architecture](docs/architecture.md) · [Tooling](docs/tooling.md) · [Configuration](docs/configuration.md) · [Platform support](docs/platform-support.md) · [Troubleshooting](docs/troubleshooting.md) · [Documentation index](docs/README.md) · [Contributing](CONTRIBUTING.md)

Licensed under [Apache-2.0](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) and [binary provenance](BINARY_PROVENANCE.md).


[Start here: use cases, examples and limitations](docs/START_HERE.md)
