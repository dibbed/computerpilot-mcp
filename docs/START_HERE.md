# Start here: ComputerPilot MCP

## Who this is for

Developers using local coding agents who need inspectable file changes and recoverable long-running jobs.

## Three practical use cases

1. Review a repository with read-only tools before modifying anything.
2. Apply a narrowly scoped edit and inspect the resulting Git diff before tests.
3. Run a long test suite as a durable job and collect its recorded outcome.

## First experience

Follow the [installation guide](installation.md), explicitly choose local HTTP, connect a compatible MCP client and read the synthetic fixture in the [recorded example](examples/read-only-demo.md). No tunnel or API key is required for this mode. Windows and Linux are supported; macOS is experimental.

## Where it fits

ComputerPilot combines local code intelligence, guarded mutations and durable jobs. Prefer a narrower file-only server when that is all you need. This is not a security certification or a performance comparison. Never expose the local HTTP endpoint publicly.

| Reference project | Scope stated in its documentation |
| --- | --- |
| [MCP Filesystem server](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem) | Focused file operations |
| [Remote Desktop Commander](https://github.com/desktop-commander/remote-desktop-commander) | Hosted remote MCP relay to a user's computer |

Documentation-based comparison, reviewed 2026-12-07; no comparative latency, quality or security tests were run.

## Inspectable evidence

[Recorded tool responses](examples/read-only-demo.md) and [release validation](../README.md#validation-and-releases).

## Feedback

[Report installation friction or a reproducible issue](https://github.com/dibbed/computerpilot-mcp/issues/new/choose). Include OS, version, minimal reproduction and expected versus actual behavior. Never include API keys, personal data or production backups.
