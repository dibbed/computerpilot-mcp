"""Bounded host-staged bytes and digest-verified owned browser transfers.

No user-supplied filesystem destination or browser access to local paths.
Playwright may buffer a download before its size can be verified; the output
cap applies to accepted artifacts, not to all bytes received on the network.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import SETTINGS
from core.errors import ToolError
from core.interaction.engine import NotDispatched
from core.state_paths import unlinked_directory_tree, unlinked_regular_file

MAX_TRANSFER_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Upload:
    name: str
    content: bytes
    sha256: str
    expires: float


def stage_bytes(uploads: dict[str, Upload], name: str, content: bytes) -> str:
    if (
        not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name)
        or name.endswith(".") or type(content) is not bytes or not 1 <= len(content) <= MAX_TRANSFER_BYTES
    ):
        raise ToolError("interaction_upload_invalid", "Use a bounded byte payload and safe explicit file name.")
    now = time.monotonic()
    for key in tuple(uploads):
        if uploads[key].expires <= now:
            del uploads[key]
    digest = hashlib.sha256(name.encode() + b"\0" + content).hexdigest()
    if digest not in uploads and len(uploads) >= 4:
        raise ToolError("interaction_upload_capacity", "Surface upload staging capacity reached.")
    uploads[digest] = Upload(name, content, hashlib.sha256(content).hexdigest(), now+120)
    return digest


def get_upload(uploads: dict[str, Upload], ticket: str) -> Upload:
    item = uploads.get(ticket)
    if item is None or item.expires <= time.monotonic():
        raise NotDispatched("interaction_upload_missing", "The host-staged upload is missing or expired.")
    return item


async def upload_bytes(handle: Any, item: Upload, timeout_ms: int) -> None:
    await handle.set_input_files(
        {"name": item.name, "mimeType": "application/octet-stream", "buffer": item.content},
        timeout=timeout_ms,
    )
    actual = await asyncio.wait_for(handle.evaluate("""async (el) => {
        if (el.files.length!==1 || el.files[0].size>1048576 || !crypto.subtle) return null;
        const f=el.files[0];
        const hash=await crypto.subtle.digest('SHA-256',await f.arrayBuffer());
        return [f.name, f.size, Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('')];
    }"""), timeout=timeout_ms/1000)
    if actual != [item.name, len(item.content), item.sha256]:
        raise RuntimeError("Uploaded file content could not be verified.")


def download_path(owner: str, request_id: str) -> Path:
    root = SETTINGS.browser_download_dir.absolute()
    if not unlinked_directory_tree(root, allow_missing=True):
        raise NotDispatched("interaction_download_storage", "Download storage has a linked parent.")
    root.mkdir(parents=True, exist_ok=True)
    if not unlinked_directory_tree(root):
        raise NotDispatched("interaction_download_storage", "Download storage is not a trusted directory.")
    key = hashlib.sha256((owner+"\0"+request_id).encode()).hexdigest()
    return root / ("interaction-"+key+".bin")


def _read_bounded(path: Path) -> bytes:
    if not unlinked_regular_file(path):
        raise ValueError("Invalid download file")
    before = path.lstat()
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError("File identity changed")
        content = stream.read(MAX_TRANSFER_BYTES+1)
    if not 1 <= len(content) <= MAX_TRANSFER_BYTES:
        raise ValueError("Download exceeds accepted size")
    return content


async def download_verified(handle: Any, destination: Path, sha256: str, expected_url: str, timeout_ms: int) -> int:
    frame = await handle.owner_frame()
    if frame is None:
        raise RuntimeError("Download source disappeared.")
    async with frame.page.expect_download(timeout=timeout_ms) as event:
        await handle.click(timeout=timeout_ms)
    download = await event.value
    try:
        if download.url != expected_url:
            raise RuntimeError("Download URL differs from the prepared link.")
        temporary = Path(await asyncio.wait_for(download.path(), timeout=timeout_ms/1000))
        data = _read_bounded(temporary)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise RuntimeError("Downloaded bytes did not match the authorized digest.")
        if not unlinked_directory_tree(destination.parent):
            raise RuntimeError("Download storage changed.")
        created = False
        try:
            with destination.open("xb") as stream:
                created = True
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if _read_bounded(destination) != data:
                raise RuntimeError("Downloaded artifact could not be verified.")
        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise
        return len(data)
    finally:
        await download.delete()
