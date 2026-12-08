# Security Policy

ComputerPilot MCP intentionally exposes powerful local capabilities including filesystem mutation, process execution, browser automation, durable jobs, Git operations, and Windows desktop automation when supported.

Treat access to the MCP endpoint as equivalent to granting a development agent access to the OS account that runs the server.

## Reporting a vulnerability

Please do not open a public issue, discussion, or pull request for a suspected vulnerability that could expose credentials, allow unintended local execution, bypass a safety boundary, or compromise release/runtime verification.

Preferred reporting path:

1. Use GitHub Private Vulnerability Reporting / Security Advisories for this repository if available.
2. If private reporting is unavailable, contact the maintainer through the [GitHub profile](https://github.com/dibbed/) without publishing exploit details.

Include:

- affected project version/commit;
- operating system and architecture;
- Python version;
- affected start mode (`local-http` or tunnel);
- minimal reproduction steps;
- expected vs actual behavior;
- sanitized logs or evidence.

Never include real API keys, tokens, cookies, private source, or other credentials.

## Local authority model

The server is not a sandbox around the OS account running it.

Depending on the active tool profile and platform, an authorized MCP client may be able to:

- read and modify files accessible to the account;
- start or terminate processes;
- execute commands;
- interact with browsers;
- create durable jobs and workflows;
- inspect system metadata;
- use Windows native input/UI Automation.

### External extensions trust boundaries

When external extensions are enabled (`MCP_EXTENSIONS_ENABLED=true`), reviewed provider executables run with the permissions of the OS user running the server.

- **Not an OS sandbox**: Trust classes, environment filtering, and process group / Job Object ownership restrict communication channels and manage process trees, but they do not provide an OS-level sandbox.
- **Environment isolation**: Providers receive a minimal private environment. Full parent environments, wildcards, and arbitrary paths are not passed. Credential references are resolved in private memory and scrubbed before logs, audits, health snapshots, and artifacts.
- See [Extension authoring contracts](docs/development/MCP-EXTENSION-AUTHORING.md) and [Agent contract](docs/development/contributor-contract.md) for full trust policy definitions.

Run it only under an account whose local permissions match the access you intend to grant.

### Threat model and restricted observation

The default `MCP_TOOL_PROFILE=full` intentionally retains the running account's ordinary OS access, including declared effects outside a command's working directory. There is no mandatory sandbox or workspace confinement. This is a trusted-owner configuration, not a least-privilege deployment for arbitrary remote clients. Resource and ownership fences remain mandatory correctness mechanisms.

The optional `MCP_TOOL_PROFILE=sandbox` exposes a separate, deliberately narrow Windows Sandbox guest launcher. Host tools and external extensions are denied by dispatch. Guest network, clipboard, host shares, printer, microphone, camera and vGPU are disabled in the generated configuration, with Protected Client requested. The OS feature must be available; there is no host-command fallback. Launch acceptance is not isolation attestation or proof of guest completion. Configurations persist locally and must not contain credentials. This does not sandbox the MCP server itself, implement per-client identity, or make the full profile safe for untrusted clients. Actual guest isolation must be validated on the target Windows installation.

The optional `MCP_TOOL_PROFILE=observer` is a static native dispatch allowlist, with external extensions rejected at startup and unavailable at dispatch. It does not confer per-client authentication or a filesystem access boundary. File observation can expose secrets; read operations may create local artifacts, and the runtime still maintains its own state.

| Threat / failure | Existing control | Remaining boundary |
|---|---|---|
| Unapproved tool or extension dispatch | Native allowlist, extension eligibility, observer extension denial | Authenticate the endpoint; no general multi-tenant identity model |
| Conflicting managed writes | Cooperative claims and durable admission | Arbitrary executable effects, hooks and external programs are not confined |
| Process ownership loss or PID reuse | Creation-time evidence, native ownership, conservative recovery | Unverifiable effects may require operator reconciliation |
| Credential exposure through files/output/logs | Private credential handling, extension redaction, metadata audit | Authorized filesystem reads and arbitrary commands can access account-readable secrets |
| Untrusted Git hook/filter | Host-exclusive default; explicit repository mode only for reviewed effects | Neither mode is an OS sandbox |
| Untrusted content influencing an agent | Treat tool output as data; restrict execution tools and require authorization | No complete prompt-injection defense |

Use separate OS identities and least privilege for untrusted workloads. The current release does not provide an OS-level workspace sandbox or an independently certified security boundary.

## Network exposure

### Opt-in direct HTTP client identity

Start `python main.py --transport streamable-http --client-auth-file .secrets/clients.json` to require a separately provisioned bearer token on every direct HTTP request. This mode binds only to IPv4 loopback and rejects external extensions; it does not apply to the existing stdio Secure Tunnel path or to the separate control panel. Without the flag, the existing trusted-owner local mode is unchanged.

Provision one cryptographically random 32-byte token per client (for example with `secrets.token_urlsafe(32)`), distribute each raw token privately, and put only its lowercase SHA-256 digest in the private configuration file. The file is a JSON object with a `clients` array of entries with `client_id`, `token_sha256`, and `role`. An owner has the full registered tool surface and must be trusted with the running OS account. An observer can only use an optional explicit subset of the metadata/discovery tools listed in `core/client_auth.py`; observers cannot invoke file access, command execution, workflows, jobs, cancellation, browser state, or external tools. Metadata may reveal operational information. Configure the client's `Authorization: Bearer <token>` HTTP header. Invalid, missing, or duplicate headers fail closed; duplicate identities or digests and unsupported tool grants are rejected at startup. Changing credentials requires an intentional server restart. The credential file must be a regular, nonlinked file. POSIX group/world-writable files are rejected. Keep the parent directory and, on Windows, the file ACL restricted to trusted administrators; these checks do not verify Windows ACLs or protect an untrusted parent directory.

This is authentication and tool-level authorization for direct HTTP, not cross-tenant resource isolation, OAuth token issuance, or independent certification. A trusted owner retains ordinary OS access and can interfere with other owners. Separate OS identities and runtime state are still necessary for mutually untrusted operators. No client identity is inferred from unverified MCP arguments or stdio tunnel metadata.

The direct Streamable HTTP entrypoint rejects non-loopback bind addresses, including wildcard addresses and hostnames. The control panel remains loopback-only by default. Local unauthenticated access is still trusted-owner access; loopback is not client authentication.

Do not directly expose:

- `127.0.0.1:8765/mcp`
- `127.0.0.1:8766/`

to an untrusted network.

The control panel adds host/origin checks and a session control token for guarded local mutations, but it is still intended for local operator use.

## Secrets

Tunnel credentials should be supplied through environment variables or:

```text
.secrets/control_plane_api_key.txt
```

`.secrets/` and local `.env` files are ignored by Git.

Do not put credentials in durable job idempotency keys, Git commit messages, issue reports, workflow descriptions, or other metadata that may be retained.

## Managed Secure Tunnel runtime

The repository and project release archives do not vendor tunnel-client or Cloudflared executables.

Tunnel mode uses `scripts/tunnel_runtime.py` to obtain the official `openai/tunnel-client` runtime. The updater validates the selected release asset, SHA-256 data, archive paths, symlink policy, and reported binary version before publishing it into `.agent_state/tunnel-runtime/`.

A fresh installation fails closed if no verified runtime can be obtained. An already-verified managed cache may be reused when a later update check is unavailable, according to the configured update policy.

See [BINARY_PROVENANCE.md](BINARY_PROVENANCE.md).

## Local state and logs

Generated state under `.agent_state/` can include:

- durable job/workflow metadata and output;
- screenshots;
- recoverable edit backups;
- search snapshots;
- structured audit records;
- supervisor logs;
- recovery evidence;
- the managed tunnel runtime.

Project memory records live under `memory/`.

Do not publish these directories as release artifacts or attach them wholesale to issues. Sanitize logs and inspect screenshots/output before sharing.

## Language providers and native resource claims

Persistent language servers and installed package-test runners execute reviewed local code with the account's permissions; executable hashes, fixed protocol methods, environment filtering and process ownership are not an OS sandbox. Discovery never authorizes automatic installation. Keep provider configuration private and review the complete dependency supply chain.

Native cooperative resource claims fence managed edits, jobs, workflows, analyzers and file batches. They do not lock out independent editors or unmanaged external programs. After timeout/crash, uncertain ownership remains quarantined until evidence-based resolution; do not delete SQLite rows or backups to make admission succeed. Before the 0.8-to-0.9 schema upgrade, drain owners and take consistent state backups; an older runtime must use its matching pre-upgrade backup.

## Terminal command coordination

Arbitrary terminal commands (`run_process`, `run_shell`, `run_cmd`, `run_powershell`) use cooperative resource coordination. The explicit `exclusive` mode fences host-wide effects; workspace-scoped or declared access must include every shared effect. The optional legacy `access="read"` hint is not a proof of read-only behavior and does not confer concurrent read access. Native typed readers retain their read concurrency. This is a correctness and resource-safety boundary, not an authorization boundary: any client with MCP access can still execute commands permitted by the server account.

## Operation cancellation identity

`cancel_operation(operation_id)` is an explicit, process-local cancellation contract for in-flight
terminal commands. The identifier is a **bearer capability, not client authentication**. A client
that can reach the same MCP server and learns an active id can request cancellation; the server does
not derive a separate client identity from loopback HTTP or stateless streamable HTTP. Server-generated
ids use 128 bits of randomness, client ids must be 8–128 characters, and ids are not persisted, so a
restart reports `operation_not_found`. Cancellation audit records contain only a process-local keyed
correlation, never the bearer id. Do not put ids in shared logs or expose the MCP endpoint to
untrusted clients. This is not an authorization boundary: any client with MCP access can already
invoke the full tool surface. Durable jobs use the separate `cancel_job(job_id)` contract and are not
cancelled by `cancel_operation`.

## Recovery behavior

The runtime deliberately avoids blind replay of ambiguous mutations.

When an operation may have produced an external side effect but its final result was not durably recorded, it can remain `uncertain` until reconciled from evidence or explicitly acknowledged by an operator.

This reduces duplicate side effects but does not turn arbitrary external commands into transactions.

## Dependency and release trust

Release packaging is generated from tracked Git blobs and rejects forbidden runtime/secret/build-state paths. Published releases include `SHA256SUMS.txt`.

GitHub release publication is gated on the repository's CI, platform validation, and packaging workflows for the same release SHA.

These controls reduce accidental release drift; they are not a formal security certification or guarantee.

## Dependency advisory validation (2026-12-07)

The [OSV lock audit](docs/security/DEPENDENCY-AUDIT-2026-12-07.md) records dependency upgrades and the retired Python 3.10 Pillow exposure. v0.11.0 requires Python 3.11+ and Pillow 13; the follow-up audit of 59 locked registry versions found no matches. Earlier releases are not covered by this result. A zero-match lock audit does not establish host isolation, runtime security, or an independent security audit.
