# Read-only MCP demo

This example uses a synthetic [text fixture](demo.txt). It does not require a remote tunnel, credentials, private files or destructive actions.

Start the server using the [local HTTP instructions](../installation.md) and connect an MCP client. Replace `<checkout>` with the actual absolute checkout path in the requests.

## Runnable check

Start the local HTTP server in the observer profile (extensions disabled). In a second terminal in the checkout, run `python -m scripts.read_only_demo` using the server environment. Use `--port` for a non-default loopback port. The script only verifies a bounded read of the public fixture; it does not benchmark the runtime or prove filesystem confinement.

## Read a single line

Request to `read_file`:

```json
{"path":"<checkout>/docs/examples/demo.txt","start_line":1,"end_line":1,"max_chars":32}
```

Observed response fields (absolute local path omitted):

```json
{"ok":true,"encoding":"utf-8","content":"ComputerPilot MCP\n","chars":18,"start_line":1,"end_line":1,"offset":0,"truncated":false,"next_offset":null}
```

## Read a bounded window

Request to `read_file`:

```json
{"path":"<checkout>/docs/examples/demo.txt","max_chars":12}
```

Observed response fields:

```json
{"ok":true,"encoding":"utf-8","content":"ComputerPilo","chars":12,"offset":0,"truncated":true,"next_offset":12}
```

The calls were executed against the active Windows ComputerPilot MCP server on 2026-11-30. These are selected fields from actual tool responses, not mock output or a benchmark. The active server may differ from the edited checkout. Use the supplied offset to continue reading when a response is truncated.

For a larger coding workflow, see [tooling](../tooling.md).
