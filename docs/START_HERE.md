# Start here: ComputerPilot MCP

ComputerPilot connects AI agents to an operator-controlled computer using typed MCP tools. It is intended for coding, computer use and general local automation, not exclusively an IDE integration.

## Choose a workflow

| Goal | Start with | Requirements and limits |
| --- | --- | --- |
| Understand a checkout | Read-only fixture, file search, project summary | Observer or appropriate coding profile; no confidentiality boundary |
| Implement and verify a change | Git diff, guarded edits, test tools | Coding/full profile, explicit operator authorization |
| Inspect a browser workflow | Playwright and semantic page actions | Browser dependencies and authorized site access |
| Operate a desktop application | Native Windows UI Automation and screenshot tools | Interactive Windows host; not native Linux/macOS desktop support |
| Work with a document | DOCX, XLSX, PDF tool domains | Documents/full profile; supported formats and operations vary |
| Run long tasks | Durable jobs, resource claims, status and cancellation | Appropriate profile; recovery depends on evidence and process ownership |

## First experience without credentials

Follow [local HTTP setup](installation.md#try-local-http-first) with `MCP_TOOL_PROFILE=observer` and extensions disabled. The observer catalog allows observation; it is not an OS sandbox. Keep the listener on loopback and use a disposable checkout or separate restricted account when isolation is required.

From a second terminal in the checkout:

```powershell
.\.venv\Scripts\python.exe -m scripts.read_only_demo
```

On Linux use `.venv/bin/python -m scripts.read_only_demo`. The example reads only the included synthetic fixture and checks its bounded result. It does not start a tunnel, make an arbitrary shell call or modify a project file. See [the recorded workflow](examples/read-only-demo.md).

## Why a unified runtime?

The same tool catalog can combine development, browser, document and process operations. Explicit resource claims and durable state help coordinate work, recover interruptions and avoid blind replay after uncertain effects. They do not provide isolation or a universal safety guarantee. Choose narrower servers when you only need a file reader or browser automation.

[Detailed comparison and trade-offs](COMPARISON.md) · [Tool profiles](tooling.md#profiles) · [Platform support](platform-support.md) · [Security](../SECURITY.md)

## Feedback

[Report actual first-use friction](https://github.com/dibbed/computerpilot-mcp/issues/new/choose). Include OS, Python version, published release or commit, profile, exact command and redacted output. Never include API keys, private files, cookies, or confidential documents. Independent usability feedback is not yet a controlled onboarding study.
