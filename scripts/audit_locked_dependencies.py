"""Query OSV for every registry-pinned version in uv.lock; Python 3.11+."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OSV_URL = "https://api.osv.dev/v1/querybatch"


def registry_packages(raw: bytes) -> list[tuple[str, str]]:
    if sys.version_info < (3, 11):  # noqa: UP036 - standalone audit diagnoses unsupported interpreters
        raise RuntimeError("Run the optional lock audit using Python 3.11 or newer.")
    tomllib = importlib.import_module("tomllib")
    lock = tomllib.loads(raw.decode("utf-8"))
    packages = sorted({
        (row["name"], row["version"])
        for row in lock["package"] if "registry" in row.get("source", {})
    })
    if not packages:
        raise ValueError("No registry package versions found in lockfile.")
    return packages


def query_lock(raw: bytes) -> dict[str, Any]:
    packages = registry_packages(raw)
    rows = []
    for start in range(0, len(packages), 100):
        batch = packages[start:start + 100]
        queries = [
            {"package": {"ecosystem": "PyPI", "name": name}, "version": version}
            for name, version in batch
        ]
        request = urllib.request.Request(
            OSV_URL, data=json.dumps({"queries": queries}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "ComputerPilot-lock-audit"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)["results"]
        if not isinstance(result, list) or len(result) != len(batch):
            raise ValueError("OSV returned an incomplete query response.")
        for (name, version), item in zip(batch, result, strict=True):
            ids = sorted({entry["id"] for entry in item.get("vulns", [])})
            rows.append({"name": name, "version": version, "advisory_ids": ids})
    return {
        "lock_sha256": hashlib.sha256(raw).hexdigest(),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "source": "OSV querybatch PyPI",
        "scope": ("all registry entries in uv.lock; includes development and platform-conditional packages, "
                  "excludes unlocked optional packages"),
        "package_count": len(rows),
        "results": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=Path("uv.lock"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = query_lock(args.lock.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    findings = [row for row in report["results"] if row["advisory_ids"]]
    print(json.dumps({"packages": report["package_count"], "matched_versions": findings}))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
