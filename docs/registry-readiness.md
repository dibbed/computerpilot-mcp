# Official MCP Registry readiness

Proposed identity: io.github.dibbed/computerpilot-mcp. The official registry requires namespace ownership and validates package metadata. MCPB artifacts must be hosted on supported release services and have a SHA-256 digest. See:
- https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/server-json/official-registry-requirements.md
- https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/package-types.mdx
- https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/cli/commands.md

Use an MCPB distribution rather than treating an existing source/release ZIP as a bundle. Candidate distribution design: local stdio, explicit Windows/Linux platform support only, pinned dependencies, persistent writable user state outside extracted package, restricted default profile, no embedded credentials. Native optional components and browser binaries must have documented installation requirements. Validate clean extraction, real client initialization, tool invocation, upgrades, state persistence and uninstall behavior on each advertised platform. UV-based MCPB support requires client verification; do not assume all clients support it.

The repository now includes a deterministic source-bundle builder and a metadata generator. The UV-based MCPB uses the existing locked project dependencies, an explicit dedicated state directory outside the extracted package, and the observer profile by default. Full account-level access is an explicit choice. The bundle does not contain browser binaries, production state, secrets, or a tunnel executable. Windows UIA dependencies are optional in the source project; native desktop acceptance is still required.

Build from a committed Git tree, then generate metadata from the actual artifact:

    python -m scripts.build_mcpb --ref HEAD --version 0.11.0 --output dist/computerpilot-0.11.0.mcpb
    python -m scripts.registry_candidate --bundle dist/computerpilot-0.11.0.mcpb --version 0.11.0 --output dist/server.json
    python -m scripts.verify_mcpb --bundle dist/computerpilot-0.11.0.mcpb --output dist/bundle-verification.json
    mcp-publisher validate dist/server.json

The generator checks the declared platforms, name/version and digest; it does not prove runtime compatibility, release availability, or namespace ownership. The PyPI distribution is separately tested, but is not advertised as published until the first upload is verified. The v0.11.0 release workflow builds the deterministic MCPB, verifies the exact bundle and includes it with server.json and checksums among the GitHub release assets. Registry publication remains a separate authorized action. See the [official UV manifest example](https://github.com/modelcontextprotocol/mcpb/blob/main/examples/hello-world-uv/manifest.json). Use the schema version in the generator and recheck official requirements at release time. Authenticate as the repository owner and verify the actual uploaded artifact bytes before publication. The f423f20 candidate passed the official JSON schemas and extracted Windows and Ubuntu WSL2 UV stdio read acceptance. This does not certify publication or client installation. No registry publication or release was performed.
