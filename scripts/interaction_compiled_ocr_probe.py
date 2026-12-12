"""Compare a compiled WinRT OCR fixture, not a production provider or acceptance certificate."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from core.interaction.vision import _ocr_stage
from core.process_ownership import spawn_owned_process

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 15.0


def compile_probe(output: Path) -> Path:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    kit = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10/UnionMetadata"
    metadata = sorted(p for p in kit.glob("*/Windows.winmd")
                      if all(part.isdigit() for part in p.parent.name.split(".")))
    if not metadata or not (framework / "csc.exe").is_file():
        raise RuntimeError("The installed Windows SDK/.NET compiler is unavailable.")
    refs = [framework / name for name in ("System.Runtime.WindowsRuntime.dll", "System.Runtime.dll",
                                          "System.Threading.Tasks.dll", "System.IO.dll")]
    exe = output / "probe.exe"
    source = ROOT / "tests/fixtures/interaction_ocr_probe.cs"
    result = subprocess.run(
        [str(framework / "csc.exe"), "/nologo", "/target:exe", "/platform:x64", f"/out:{exe}",
         f"/r:{metadata[-1]}", *(f"/r:{p}" for p in refs if p.is_file()), str(source)],
        capture_output=True, timeout=30, check=False,
    )
    if result.returncode or not exe.is_file():
        raise RuntimeError(f"Synthetic WinRT fixture compilation failed (exit {result.returncode}).")
    return exe


def synthetic_payload() -> bytes:
    image = Image.new("RGB", (600, 180), "white")
    ImageDraw.Draw(image).text((30, 45), "APPLY FIXTURE", fill="black", font=ImageFont.truetype(
        str(Path(os.environ["WINDIR"]) / "Fonts/arial.ttf"), 36))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue())


def trial(exe: Path, payload: bytes, iteration: int) -> dict[str, Any]:
    started = time.monotonic()
    allowed = {"systemroot", "windir", "path", "temp", "tmp", "userprofile", "localappdata",
               "appdata", "programfiles", "programfiles(x86)", "systemdrive"}
    env = {k: v for k, v in os.environ.items() if k.casefold() in allowed}
    row: dict[str, Any] = {"iteration": iteration, "ok": False}
    with tempfile.TemporaryFile() as diagnostic:
        proc = spawn_owned_process([str(exe)], cwd=exe.parent, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=diagnostic, creationflags=0x08000000,
                                   require_native=True)
        try:
            remaining = started + TIMEOUT - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired([str(exe)], TIMEOUT)
            stdout, _ = proc.process.communicate(payload, timeout=remaining)
            row.update(exit=proc.returncode, exact_match=stdout.strip() == b"1",
                       ok=proc.returncode == 0 and stdout.strip() == b"1" and time.monotonic() - started <= TIMEOUT)
        except subprocess.TimeoutExpired:
            row["timeout"] = True
        finally:
            proc.close_ownership()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        diagnostic.seek(0)
        row["stage"] = _ocr_stage(diagnostic.read(8192))
    row["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    exe = compile_probe(args.output)
    payload = synthetic_payload()
    rows = []
    for i in range(1, 4):
        row = trial(exe, payload, i)
        rows.append(row)
        print(json.dumps(row), flush=True)
    report = {"scope": "synthetic compiled OCR probe only", "sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
              "timeout_seconds": TIMEOUT, "trials": rows}
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if all(row["ok"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
