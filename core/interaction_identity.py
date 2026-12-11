"""Protected per-journal HMAC material; never a separate operation ledger.

Windows uses current-user DPAPI; POSIX requires an owner-only regular file.
Call only while holding the existing journal interprocess lock. A lost or
corrupt key is an explicit recovery blocker, never an invitation to replay.
"""
from __future__ import annotations

import hashlib
import hmac
import importlib
import os
import stat
import sys
from pathlib import Path

from core.errors import ToolError
from core.state_paths import unlinked_directory_tree, unlinked_regular_file

_CONTEXT = b"ComputerPilot interaction journal identity v2"
_MAX_KEY_FILE = 4096
MAX_INTERACTION_PAYLOAD = 128 * 1024


def _protect(key: bytes) -> bytes:
    if os.name == "nt":
        win32crypt = importlib.import_module("win32crypt")
        return b"DPAPI2\0" + bytes(win32crypt.CryptProtectData(key, "ComputerPilot journal", _CONTEXT, None, None, 1))
    if os.name == "posix":
        return b"POSIX2\0" + key
    raise OSError("Unsupported protected key storage")


def _unprotect(data: bytes) -> bytes:
    if os.name == "nt" and data.startswith(b"DPAPI2\0"):
        win32crypt = importlib.import_module("win32crypt")
        return bytes(win32crypt.CryptUnprotectData(data[7:], _CONTEXT, None, None, 1)[1])
    if os.name == "posix" and data.startswith(b"POSIX2\0"):
        return data[7:]
    raise ValueError("Invalid key format")


def _read(path: Path) -> bytes:
    if not unlinked_regular_file(path):
        raise ValueError("Invalid key file")
    before = path.lstat()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError("Invalid key identity")
        if sys.platform != "win32" and os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("Key permissions are not private")
        data = stream.read(_MAX_KEY_FILE + 1)
    if len(data) > _MAX_KEY_FILE:
        raise ValueError("Oversized key file")
    key = _unprotect(data)
    if len(key) != 32:
        raise ValueError("Invalid key length")
    return key


def journal_key(path: Path, *, create: bool) -> bytes:
    target = path.with_name(path.name + ".interaction-key")
    try:
        if not unlinked_directory_tree(target.parent):
            raise ValueError("Linked key directory")
        if target.exists() or target.is_symlink() or not create:
            return _read(target)
        key = os.urandom(32)
        protected = _protect(key)
        if not 0 < len(protected) <= _MAX_KEY_FILE:
            raise ValueError("Invalid protected key")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(target, flags, 0o600), "wb") as stream:
            stream.write(protected)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix":
            fd = os.open(target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return _read(target)
    except Exception:
        # Never include key data, OS error text or untrusted paths in errors.
        raise ToolError("interaction_identity_unavailable", "Protected interaction identity key is unavailable.") from None


def key_id(key: bytes) -> str:
    return hashlib.sha256(_CONTEXT + key).hexdigest()[:32]


def action_digest(key: bytes, owner: str, request_id: str, payload: bytes) -> str:
    if type(payload) is not bytes or not 0 < len(payload) <= MAX_INTERACTION_PAYLOAD:
        raise ToolError("interaction_invalid_request", "Invalid bounded interaction action payload.")
    prefix = _CONTEXT + b"\0" + owner.encode("ascii") + b"\0" + request_id.encode("ascii") + b"\0"
    return hmac.new(key, prefix + payload, hashlib.sha256).hexdigest()
