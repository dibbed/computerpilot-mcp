"""Prevent growth of existing high-complexity functions using Ruff C901 evidence."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "docs" / "development" / "complexity-budget.json"
THRESHOLD = 25


def violations(current: dict[str, int], baseline: dict[str, int]) -> list[str]:
    return [
        f"{name}: complexity {score} exceeds {baseline.get(name, THRESHOLD)}"
        for name, score in sorted(current.items()) if score > baseline.get(name, THRESHOLD)
    ]


def _function_names(path: Path) -> dict[tuple[int, str], str]:
    names: dict[tuple[int, str], str] = {}

    def visit(node: ast.AST, prefix: tuple[str, ...]) -> None:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = (*prefix, node.name)
            if not isinstance(node, ast.ClassDef):
                names[(node.lineno, node.name)] = ".".join(prefix)
        for child in ast.iter_child_nodes(node):
            visit(child, prefix)

    visit(ast.parse(path.read_text(encoding="utf-8-sig")), ())
    return names


def collect(root: Path = ROOT) -> dict[str, int]:
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "core", "tools", "scripts", "--select", "C901",
         "--config", f"lint.mccabe.max-complexity={THRESHOLD}", "--output-format=json", "--no-cache"],
        cwd=root, capture_output=True, text=True, timeout=60, check=False,
    )
    if result.returncode not in {0, 1}:
        raise RuntimeError(f"Complexity measurement failed: {result.stderr[:1000]}")
    diagnostics: list[dict[str, Any]] = json.loads(result.stdout)
    current: dict[str, int] = {}
    files: dict[Path, dict[tuple[int, str], str]] = {}
    for item in diagnostics:
        path = Path(item["filename"]).resolve()
        match = re.fullmatch(r"`([^\x60]+)` is too complex \((\d+) > (\d+)\)", item["message"])
        if item["code"] != "C901" or match is None or int(match[3]) != THRESHOLD:
            raise RuntimeError("Unexpected complexity diagnostic")
        if path not in files:
            files[path] = _function_names(path)
        key = (int(item["location"]["row"]), match[1])
        qualified = files[path].get(key)
        if qualified is None:
            raise RuntimeError(f"Cannot identify function at {path}:{key[0]}")
        name = f"{path.relative_to(root).as_posix()}::{qualified}"
        if name in current:
            raise RuntimeError(f"Ambiguous complexity baseline key: {name}")
        current[name] = int(match[2])
    return current


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initialize", action="store_true", help="Create the initial baseline; refuses to overwrite it.")
    args = parser.parse_args()
    current = collect()
    if args.initialize:
        with BASELINE.open("x", encoding="utf-8") as handle:
            json.dump(current, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print(f"Recorded {len(current)} existing functions above {THRESHOLD}.")
        return 0
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    problems = violations(current, baseline)
    for problem in problems:
        print(problem)
    print(f"Complexity budget: {len(current)} existing high-complexity functions, {len(problems)} regressions.")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
