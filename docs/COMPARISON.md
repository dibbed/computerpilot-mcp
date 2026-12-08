# Choosing an MCP tool server

ComputerPilot is a local-first general computer-use and automation runtime. Its distinguishing design combines typed development, browser, Windows desktop and document operations with durable local jobs, cooperative resource claims, explicit execution evidence and recovery. The right server depends on what access you need.

## Documented scope (reviewed 2026-12-07)

| Project | Documented emphasis | When to consider it |
| --- | --- | --- |
| [ComputerPilot MCP](../README.md) | Local development and computer-use tool domains, document operations, job/workflow persistence, resource coordination and reconciliation. Windows/Linux release targets; native Windows desktop UIA. | When a workflow spans multiple tool domains or needs inspectable long-running work. |
| [MCP Filesystem](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem) | File reading, writing and search within allowed directories/Roots; stdio and Streamable HTTP. | When scoped filesystem access is sufficient; a broad computer-use runtime is unnecessary. |
| [Desktop Commander MCP](https://github.com/wonderwhy-er/DesktopCommanderMCP) | Terminal, persistent process interaction, filesystem search and editing; local and remote workflows. | When shell and filesystem interaction are the primary requirement. |
| [Remote Desktop Commander](https://github.com/desktop-commander/remote-desktop-commander) | Hosted OAuth-connected remote access to the filesystem and terminal of a paired machine. | When its managed remote connection and deployment model fit the operator. |
| [Windows MCP Server](https://github.com/deploymenttheory/windows-mcp-server) | Windows accessibility-tree UIA, input, screenshots, applications, PowerShell and system controls, with policy configuration. | When native Windows desktop and system administration are the main focus. |
| [Playwright MCP](https://github.com/microsoft/playwright-mcp) | Browser interaction using structured accessibility snapshots and Playwright capabilities. | When browser automation alone is enough. |

## Technical trade-offs

| Concern | ComputerPilot design and evidence |
| --- | --- |
| Execution boundaries | [Typed operations and tool profiles](tooling.md) rather than routing all work through an unrestricted shell. The full catalog still runs under the host account. |
| Concurrent work | [Resource claims and execution contracts](architecture.md) coordinate cooperating operations. Declarations are not a security sandbox. |
| Long-running work | [Durable jobs, checkpoints and reconciliation](architecture.md) record outcomes and surface uncertain effects rather than assuming success. |
| Operator access | Local loopback setup or separately configured Secure Tunnel. Do not expose unauthenticated local HTTP publicly; other projects have different access models. |
| Platform breadth | [Explicit platform matrix](platform-support.md). Native Windows UIA is not equivalent to Linux browser and process support. |
| Validation | [Live CI](https://github.com/dibbed/computerpilot-mcp/actions), platform acceptance and release artifacts. Latest workflow outcomes may differ; see exact commit checks. |

This comparison is based on the linked primary documentation, not a feature-by-feature audit of competitor internals. A narrow equivalent filesystem-read benchmark has since been executed on Windows; see [raw methodology and results](development/MATURITY-VALIDATION-2026-12-07.md#equivalent-mcp-filesystem-comparison). No comparative browser, desktop, security, cost or usability benchmarks were executed, and the absence of a feature in this summary does not mean a competitor lacks it. Prefer least-privilege, narrowly scoped tooling when practical.
