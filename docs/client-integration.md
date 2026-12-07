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
