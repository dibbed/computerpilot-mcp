# Installation

ComputerPilot MCP can be run from a Git checkout or a published release archive.

## Requirements

- Python 3.10 or newer.
- Windows or Linux. macOS source execution is experimental and unsupported; no new official macOS packages are produced.
- Git when using a source checkout.
- `sh` on Linux/macOS.
- Internet access on the first Secure Tunnel startup unless a verified managed runtime cache already exists.
- A control-plane API key for Secure Tunnel mode.

Optional:

- Playwright + browser runtime for browser automation.
- `pyright-langserver` on `PATH` for LSP tools.
- PowerShell/pwsh for PowerShell-specific execution on hosts where it is available.

## Source checkout

```sh
git clone https://github.com/dibbed/computerpilot-mcp.git
cd computerpilot-mcp
```

The recommended launchers create/reuse `.venv` and install/validate project requirements.

## Try local HTTP first

Local HTTP mode does not require tunnel credentials and binds to loopback.

### Windows

```powershell
$env:MCP_START_MODE = "local-http"
.\START_MCP.bat
```

### Linux/macOS

```sh
MCP_START_MODE=local-http ./start_mcp.sh
```

If executable mode was lost while copying files on POSIX:

```sh
chmod +x start_mcp.sh
```

Endpoints:

- MCP: `http://127.0.0.1:8765/mcp`
- control panel: `http://127.0.0.1:8766/`

## Secure Tunnel mode

Tunnel mode is the launcher default.

Supply the control-plane API key through the environment:

```powershell
$env:CONTROL_PLANE_API_KEY = "<your-key>"
.\START_MCP.bat
```

or:

```sh
export CONTROL_PLANE_API_KEY="<your-key>"
./start_mcp.sh
```

A local secret file is also supported:

```text
.secrets/control_plane_api_key.txt
```

An explicit tunnel profile can be supplied with:

```text
MCP_TUNNEL_PROFILE=<profile>
```

The launcher resolves a verified upstream runtime into `.agent_state/tunnel-runtime/`. The project does not ship the upstream tunnel executable inside its release archives.

## Release archives

For 0.9.0, read the [upgrade and rollback procedure](V0.9.0-RELEASE-NOTES.md#upgrade-and-rollback) before reusing 0.8.0 state. Workflow/job schemas migrate from 6/3 to 11/4. Drain owners, make consistent SQLite backups and upgrade sharing processes together. An older binary needs matching pre-upgrade state; disabling features does not reverse migrations.

Future official releases provide (existing versioned releases, including 0.9.0, retain their original assets):

- Windows amd64 ZIP
- Linux amd64 tar.gz
- Linux arm64 tar.gz
- `SHA256SUMS.txt`

Download them from the [GitHub Releases](https://github.com/dibbed/computerpilot-mcp/releases) page and verify the checksum manifest before use.

Each archive includes `RELEASE-MANIFEST.json` describing the project version, source commit, target, and managed-runtime policy.

## Browser automation

Install optional browser dependencies:

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
```

Then validate a real disposable browser launch:

```sh
python -m scripts.doctor --mode local-http --browser
```

Firefox and WebKit can also be used when their Playwright runtimes are installed.

## LSP/code intelligence

LSP-backed tools expect a trusted discovered:

```text
pyright-langserver --stdio
```

on `PATH`.

Install Pyright with the operator's normal tooling. The pip launcher resolves Node through `PATH`; ComputerPilot adds the discovered Node directory to the language-server environment without inheriting the rest of the parent environment. If Node is not installed system-wide, use the optional bundled runtime:

```sh
python -m pip install "pyright[nodejs]"
```

ComputerPilot MCP does not install a language server implicitly and does not accept an arbitrary language-server executable from an MCP caller.

Real Pyright acceptance (cross-file definitions, references, diagnostics, edit synchronization, restart and owned cleanup) passed on Linux and Windows. macOS real-provider execution and other providers remain unverified. Persistent Python/TypeScript/PHP sessions are opt-in through reviewed local configuration, `MCP_LSP_PERSISTENT_ENABLED` and `MCP_LSP_PROVIDERS_CONFIG`. Catalog/health reads do not start them. See [configuration](configuration.md#persistent-language-providers) and [real-provider limits](development/REAL-LSP-PROVIDER-ACCEPTANCE-2026-10-26.md).

## Validate the installation

Startup/tool construction:

```sh
python main.py --check
```

Health smoke:

```sh
python -m scripts.health_check --json
```

Full local Doctor:

```sh
python -m scripts.doctor --mode local-http
```

Doctor prints `RUN` with each check's timeout before dispatch and `PASS` only after the owned process tree is cleaned up.
The health smoke allows 30 seconds per response and 90 seconds overall; run it directly to see the active phase on stderr.
Its server uses disposable state and memory initialized before server imports, so the probe does not open operator job/workflow databases.
Bootstrap bounds the cached fingerprint probe to 30 seconds and the full Doctor to 900 seconds. Timeout and cleanup
failures in full validation stop startup without recording success. A cache miss requires full validation;
native process cleanup may add bounded drain time.

Cross-platform release validation:

```sh
python -m scripts.platform_validation --json
```

## Next steps

- [Configuration](configuration.md)
- [Platform support](platform-support.md)
- [Tooling and workflows](tooling.md)
- [Troubleshooting](troubleshooting.md)
