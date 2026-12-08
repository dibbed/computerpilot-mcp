"""Generate registry metadata for a separately built and verified MCPB artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

REPO = "https://github.com/dibbed/computerpilot-mcp"


def metadata(bundle: Path, version: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a stable three-component release version")
    if bundle.suffix != ".mcpb" or not re.fullmatch(r"[a-zA-Z0-9._-]+", bundle.name):
        raise ValueError("Expected a versioned MCPB artifact, not a source archive")
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("version") != version or manifest.get("name") != "computerpilot-mcp":
            raise ValueError("Bundle name/version mismatch")
        if not manifest.get("server"):
            raise ValueError("Bundle server metadata is missing")
        platforms = manifest.get("compatibility", {}).get("platforms", [])
        if not platforms or not set(platforms) <= {"win32", "linux"}:
            raise ValueError("Only explicitly supported Windows/Linux platforms may be advertised")
    digest = hashlib.sha256()
    with bundle.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
        "name": "io.github.dibbed/computerpilot-mcp",
        "title": "ComputerPilot MCP",
        "description": "Local computer-use MCP runtime with files, browser, documents, durable jobs and recovery.",
        "repository": {"url": REPO, "source": "github"},
        "version": version,
        "packages": [{
            "registryType": "mcpb",
            "identifier": f"{REPO}/releases/download/v{version}/{bundle.name}",
            "fileSha256": digest.hexdigest(),
            "transport": {"type": "stdio"},
        }],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = metadata(args.bundle, args.version)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
