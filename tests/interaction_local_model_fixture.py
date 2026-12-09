"""Opt-in pinned native model fixture; no runtime installation/download."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psutil

from core.interaction.model_provider import LocalModelProgramPlanner
from core.process_ownership import spawn_owned_process

MODEL_SHA256 = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
SERVER_SHA256 = "62e6a5fec588ff3ea6d26a507db4373e56c850db19b39239bd30f5e7d87751cd"
MODEL_ALIAS = "cp-qwen-fixture"


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def request(port: int, key: str, path: str, body: dict[str, Any] | None = None, timeout: float = 3) -> Any:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET" if body is None else "POST", path,
                     body=None if body is None else json.dumps(body).encode(),
                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read(2_000_001)
        if response.status != 200 or len(data) > 2_000_000:
            raise OSError("Local fixture model response unavailable")
        return json.loads(data)
    finally:
        conn.close()


@contextmanager
def local_model(root: Path) -> Iterator[tuple[LocalModelProgramPlanner, dict[str, Any], str]]:
    server = Path(os.environ["CP_TEST_LOCAL_MODEL_SERVER"]).resolve(strict=True)
    model = Path(os.environ["CP_TEST_LOCAL_MODEL_WEIGHT"]).resolve(strict=True)
    if _hash(server) != SERVER_SHA256 or _hash(model) != MODEL_SHA256:
        raise RuntimeError("Pinned model fixture binary or weights changed")
    root.mkdir(parents=True, exist_ok=True)
    key = uuid.uuid4().hex + uuid.uuid4().hex
    key_file = root / "ephemeral-api-key.txt"
    key_file.write_text(key + "\n", encoding="ascii")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    allowed = {"systemroot","windir","path","temp","tmp","userprofile","localappdata","appdata","programfiles","programdata"}
    env = {k:v for k,v in os.environ.items() if k.casefold() in allowed}
    start = time.monotonic()
    with (root/"llama.log").open("wb") as log:
        proc = spawn_owned_process(
            [str(server),"-m",str(model),"--host","127.0.0.1","--port",str(port),"--alias",MODEL_ALIAS,
             "--ctx-size","4096","--threads","4","--parallel","1","--n-gpu-layers","0","--no-webui",
             "--api-key-file",str(key_file)],
            cwd=server.parent,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
            creationflags=0x08000000 if os.name=="nt" else 0,require_native=True,
        )
        try:
            while time.monotonic()-start<30:
                if proc.poll() is not None:
                    raise RuntimeError("Pinned local model process exited")
                try:
                    listening=any(c.status==psutil.CONN_LISTEN and c.laddr.port==port and c.laddr.ip=="127.0.0.1"
                                  for c in psutil.Process(proc.pid).net_connections(kind="tcp"))
                    if listening and request(port,key,"/health",timeout=1).get("status")=="ok":
                        break
                except (OSError,ValueError,psutil.Error):
                    pass
                time.sleep(.2)
            else:
                raise TimeoutError("Pinned local model did not become ready")
            info={"model":"Qwen2.5-0.5B-Instruct-Q4_K_M","model_sha256":MODEL_SHA256,
                  "model_revision":"9217f5db79a29953eb74d5343926648285ec7e67",
                  "server_revision":"llama.cpp-b6500-a7a98e0f","server_sha256":SERVER_SHA256,
                  "startup_seconds":time.monotonic()-start,"cleanup":False}
            yield LocalModelProgramPlanner(port=port,model=MODEL_ALIAS,consent=True,timeout_sec=25,api_key=key),info,key
        finally:
            proc.close_ownership()
            key_file.unlink(missing_ok=True)
            assert proc.poll() is not None
            if "info" in locals():
                info["cleanup"]=True
