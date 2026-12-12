"""Canonical stable/RC version and exact release-trigger parsing.

Only stable SemVer and numbered release candidates are supported. Python
distributions use canonical PEP 440 spelling; archives and runtime use SemVer.
"""
from __future__ import annotations

import argparse
import re

_COMPONENT = r"(?:0|[1-9][0-9]*)"
_RELEASE_VERSION = re.compile(
    rf"(?P<base>{_COMPONENT}\.{_COMPONENT}\.{_COMPONENT})(?:-rc\.(?P<rc>[1-9][0-9]*))?"
)


def python_version(version: str) -> str:
    match = _RELEASE_VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"Invalid release version: {version!r}")
    rc = match.group("rc")
    return match.group("base") + (f"rc{rc}" if rc else "")


def release_outputs(subject: str, *, manual_v012: bool = False) -> dict[str, str]:
    prefix = "release: v"
    if not subject.startswith(prefix):
        return {"publish": "false"}
    version = subject[len(prefix):]
    if (version == "0.12.0") != manual_v012:
        return {"publish": "false"}
    try:
        normalized = python_version(version)
    except ValueError:
        return {"publish": "false"}
    return {
        "publish": "true", "version": version, "tag": f"v{version}", "python_version": normalized,
        "prerelease": "true" if normalized != version else "false",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--manual-v012", action="store_true")
    args = parser.parse_args()
    for key, value in release_outputs(args.subject, manual_v012=args.manual_v012).items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
