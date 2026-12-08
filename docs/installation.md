# Installation

ComputerPilot MCP can be run from a Git checkout or a published release archive.

## Requirements

- Python 3.11 or newer (3.11 and 3.12 validated release targets). For an existing 3.10 virtual environment, stop all sharing runtime processes, preserve the runtime state, then recreate the virtual environment with a supported interpreter. The launcher will not delete or silently replace it.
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

The recommended launchers create/reuse `.venv` and install/validate project requirements. If pre-creating the environment with UV and then using these launchers, seed pip (for example, `uv venv --seed`); a bare UV environment may not contain pip. Do not recreate an active environment just to seed it.

## Try local HTTP first

Local HTTP mode does not require tunnel credentials and binds to loopback. The direct entrypoint rejects non-loopback bind addresses. Local callers must still be trusted. See [client setup](client-integration.md) and [optional bearer authentication](../SECURITY.md).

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

## Windows boot/logon recovery

After one successful foreground setup, Windows users can opt in to an
unprivileged per-user Task Scheduler task. The task runs the usual validated
launcher without an interactive console, so closing the calling terminal
does not stop ComputerPilot. It starts at the next **user logon**, not before
logon; VPN applications such as Throne may need that interactive session.

```powershell
.\scripts\boot_recovery.ps1 -Action Install -RequireAdapter "throne-tun"
.\scripts\boot_recovery.ps1 -Action Status
```

Omit `-RequireAdapter` if no specific adapter is required. The recovery
wrapper waits for the selected adapter to report up and for the normal
Windows resolver to resolve `api.openai.com`. It backs off up to 60 seconds
between checks and writes bounded logs to `.agent_state/boot-recovery.log`.
These are startup hints, not proof of actual VPN routing or control-plane
access. No system DNS, proxy, VPN settings, credentials or administrator
permissions are changed. The actual Tunnel health determines connection
success. A configured local key file and existing virtual environment are
required; the task never asks for or embeds a password or key.

The task does not start immediately on installation and never replaces an
unrelated scheduled task. Use the existing foreground launcher for initial
setup or diagnosis. A workspace-wide launch lock prevents competing
bootstrap instances, and the task refuses an already occupied panel.
Stop Supervisor through its authenticated loopback panel as usual. Before
acknowledging Stop, the panel records a workspace-local atomic
`.agent_state/panel-stop.json` intent. Automatic launcher retries, including
legacy bootstrap calls, and Boot Recovery respect the intent for the current
OS boot. Opening `START_MCP.bat` or `start_mcp.sh` manually resumes after
validation and the singleton launch lock. Direct bootstrap callers can use
`--start --manual-start` to explicitly resume. A successful manual start
restores normal recovery; Restart, console shutdown and crash recovery do
not create the panel Stop marker. Boot Recovery may resume after a verified
new boot (based on the OS boot-time observation, with a five-second tolerance).
Invalid or unreadable intent requires explicit manual start. If persisting
the intent fails, the panel reports an error instead of falsely acknowledging
Stop. No task is disabled or removed by the panel.

To disable future logon recovery permanently, after stopping the Supervisor, use:

```powershell
.\scripts\boot_recovery.ps1 -Action Remove
```

The watchdog now uses actual tunnel poll failure evidence. If a live
poller is retrying a network failure, it remains running instead of
restarting. After three transport recovery restarts, the Supervisor
limits further attempts to one per 15-minute cooldown until at least
two minutes of continuous fresh healthy polling has been observed.
The budget survives child runtime replacement (not a full Supervisor
restart). The existing upstream rejection/retry and active-work safety
guards remain in force. The transport history includes the recovery
budget and the Supervisor log records the shutdown source.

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
