# Local client integration

Start a local trusted-user server with:

    python main.py --transport streamable-http --host 127.0.0.1 --port 8765

Use the endpoint http://127.0.0.1:8765/mcp. Do not expose it directly on a network. Unauthenticated loopback grants access to local callers; tool profiles are not OS isolation. Select a restricted profile for initial inspection. For independent local bearer identities see SECURITY.md and --client-auth-file. Never put tokens in committed configuration.

Codex CLI 0.174.0: tested add/list in an isolated temporary CODEX_HOME:

    codex mcp add computerpilot --url http://127.0.0.1:8765/mcp
    codex mcp list --json

Configuration accepted; live tool calls were not verified. Temporary-home alias warning did not prevent registration.

Claude Code 2.1.241: tested add/list against a disposable server using isolated settings:

    claude mcp add --transport http --scope user computerpilot http://127.0.0.1:8765/mcp
    claude mcp list

Health check reported Connected. Model-driven tool execution not verified.

Cursor: proposed project .cursor/mcp.json configuration (not executed):

    {"mcpServers":{"computerpilot":{"url":"http://127.0.0.1:8765/mcp"}}}

Check the installed client version and use its MCP tools list before attempting a read-only synthetic file operation. Cursor was not available on PATH in the test environment.

## Application control versus client integration

The desktop application being controlled and the MCP client invoking ComputerPilot are independent roles. Telegram Desktop and ChatGPT Desktop are illustrative applications, not required accounts or APIs for general computer-use acceptance. Hosted ChatGPT authentication is required only to claim that specific hosted integration works; it is not a prerequisite for generic desktop automation. See the [current Stable scope](development/INTERACTION-V012-STABLE-SCOPE.md). Existing authentication, reviewed host, and transport limitations below remain unchanged.

## Secure Tunnel HTTP identity (advanced, not yet remotely accepted)

The bundled supervisor's existing stdio tunnel route does not carry HTTP Authorization headers. The upstream tunnel client documents a Streamable HTTP binding that forwards connector Authorization headers to the private HTTP MCP endpoint. An operator-managed HTTP binding can therefore use the local bearer policy instead of inferring a client identity from tunnel IDs, tool arguments or a control-plane API key. See the [upstream authentication flow](https://github.com/openai/tunnel-client/blob/master/docs/architecture.md#auth-and-data-flow-matrix).

Start a separate dedicated loopback instance with `--client-auth-file` and external extensions disabled, provision distinct bearer credentials and configure the upstream tunnel HTTP target to its exact loopback URL. Use a separate minimum-grant discovery credential, not a static runtime credential. With a supported tunnel-client build, set discovery-only headers via MCP_DISCOVERY_EXTRA_HEADERS (for example, Authorization: env:CP_PROBE_AUTH, with CP_PROBE_AUTH containing the complete Bearer value). For this non-OAuth bearer-policy fixture, set MCP_OAUTH_DISCOVERY=disabled. Leave MCP_EXTRA_HEADERS free of fallback Authorization. Never install a static owner credential or static observer credential as a fallback for every remote caller. The connector must actually forward its own distinct bearer header. A product surface without that capability cannot provide independent authorization through this path. This project has not performed end-to-end remote acceptance or issued OAuth tokens, and the stdio supervisor path is unchanged.

Tool-level authorization does not isolate OS files or processes from trusted owners. Forwarded bearer tokens and MCP content traverse the upstream product/tunnel path.

### Verified local tunnel acceptance

Official tunnel-client v0.0.22 (Windows amd64, verified release archive, Go local proxy) was exercised against a disposable authenticated split-runtime server. An unauthenticated synthetic observer server served as the control: it became ready and returned nine tools. The authenticated server returned 401 without a credential and one permitted tool with its observer credential, but the local proxy timed out before polling without discovery configuration. The discovery-only header plus disabled OAuth discovery enabled readiness without permitting unauthenticated runtime requests.

On clean source bd22586655b507f92e6188058dcd884849652047, the actual local proxy passed simultaneous missing/invalid/owner/observer/duplicate-header requests and a repeated matrix on new connections. Missing, invalid and duplicate credentials returned HTTP 401; owner got 157 tools; observer got exactly server_health. Observer create_file was denied before a synthetic file appeared; owner created the synthetic file and its contents were independently verified; observer health succeeded. No real hosted tunnel, user identities, or credential rotation were tested.

Reproduce with a trusted, locally verified v0.0.22 executable and a clean source checkout:

    python -m scripts.tunnel_auth_acceptance --binary PATH_TO_TUNNEL_CLIENT --output .agent_state/tunnel-acceptance.json

The test starts only loopback fixtures, uses generated credentials in disposable state, reports no tokens or endpoints, and verifies that the discovery credential is not a fallback. It must not be used to claim hosted identity, OAuth issuance, resource tenant isolation, or compatibility with every upstream build.

### Interaction Preview through a local HTTP tunnel fixture

The eight public interaction tools are an opt-in, browser-only preview, not a way to acquire an authenticated owner through stdio. The existing production stdio connector can remain unchanged while testing a separate loopback HTTP runtime. Enabling the preview does not grant effect approval or enable reviewed desktop/physical routes. External extensions remain disabled in authenticated mode, so do not add eight to a production count that includes extensions.

Run the additional local acceptance lane with a verified tunnel-client binary and a clean source checkout:

    python -m scripts.tunnel_auth_acceptance --binary PATH_TO_VERIFIED_TUNNEL_CLIENT --preview --output PATH_TO_NEW_REPORT

This exercises the exact eight public preview tool names, authenticated catalogue parity before and after new connections, browser open/observe/query/find/read-plan/close, cross-owner and observer denial, missing receipt denial, and independent approval enforcement for actions and mutation plans. It uses a synthetic loopback page and requires zero synthetic effects when approval is absent. The lane creates separate disposable state, does not use a production tunnel profile or credentials, and does not qualify hosted ChatGPT authentication, approved mutation execution through that hosted connector, or production migration.

The control-plane tunnel key is not a client owner credential. For hosted evaluation, configure independent per-client authorization on a separate HTTP binding, verify that the connector forwards the actual caller's credential, and refresh its catalogue only after authentication succeeds. Never use a shared owner fallback or relax local approval to expose preview tools. ChatGPT's documented user-authentication mechanism is [MCP-compatible OAuth 2.1](https://developers.openai.com/plugins/build/auth); its custom connector does not accept a customer-supplied arbitrary API key. The local bearer fixture is not an OAuth authorization server and cannot establish hosted account linking by itself.

For reviewed-host evaluation, provision dedicated state and memory directories (never the live supervisor state), set a fresh nonempty MCP_RUNTIME_GENERATION_ID for each process start, and use the explicit reviewed catalog with a separate local operator console. The reviewed entrypoint rejects a missing generation instead of starting a host whose durable task bindings cannot be recorded. For example, before the reviewed launch, in a PowerShell operator console:

    $env:MCP_RUNTIME_STATE_DIR = '<dedicated-state-directory>'
    $env:MCP_RUNTIME_MEMORY_DIR = '<dedicated-memory-directory>'
    $env:MCP_RUNTIME_GENERATION_ID = [guid]::NewGuid().ToString('N')

Keep these paths exclusive to the one reviewed runtime and verify recovery is enabled before admitting tasks. This does not enable a shared owner identity or grant action approval.

[Raw local identity matrix](security/evidence/2026-12-07/tunnel-local-identity-matrix.json) | [Readiness control](security/evidence/2026-12-07/tunnel-local-readiness-control.json).


### Local Windows OCR capability

Visual text grounding on Windows uses the installed 64-bit .NET Framework compiler and Windows Runtime metadata under the Windows system directories. The fixed, embedded worker is compiled in a fresh temporary directory and runs locally under native process ownership within the same OCR deadline. No additional Windows SDK, remote OCR service, account or model download is required. If the required system components or en-US OCR language capability are unavailable, grounding fails closed. OCR candidates never authorize input.
