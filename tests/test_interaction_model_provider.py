"""Bounded local HTTP provider, not an authority or remote fallback."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from core.errors import ToolError
from core.interaction.goal_program import OperationChoice
from core.interaction.model_provider import LocalModelProgramPlanner

CHOICES = (OperationChoice(operation="read",requires=(),required=True),)


@pytest.mark.parametrize("scenario",["ok","redirect","oversized","duplicate","tools","invalid","duplicate-json","timeout","chunked"])
def test_local_model_protocol(scenario: str) -> None:
    async def run() -> None:
        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                raw=await reader.readuntil(b"\r\n\r\n")
                assert raw.startswith(b"POST /v1/chat/completions HTTP/1.1")
                length=int(next(line.split(b":",1)[1] for line in raw.split(b"\r\n") if line.lower().startswith(b"content-length:")))
                body=json.loads(await reader.readexactly(length))
                assert body["stream"] is False
                prompt=json.loads(body["messages"][1]["content"])
                assert prompt=={"goal":"read fixture","catalog":[{"operation":"read","requires":[],"required":True}]}
                assert "tools" not in body
                message:dict[str,Any]={"role":"assistant","content":'{"operations":["read"]}'}
                if scenario=="tools":
                    message["tool_calls"]=[{"function":{"name":"send"}}]
                if scenario=="invalid":
                    message["content"]='{"operations":["read"],"command":"bad"}'
                if scenario=="duplicate-json":
                    message["content"]='{"operations":["read"],"operations":["send"]}'
                response=json.dumps({"choices":[{"finish_reason":"stop","message":message}]}).encode()
                if scenario=="timeout":
                    await asyncio.sleep(.2)
                    return
                status=b"302 Found" if scenario=="redirect" else b"200 OK"
                headers=b"Content-Type: application/json\r\n"
                headers+=b"Content-Length: "+(b"999999" if scenario=="oversized" else str(len(response)).encode())+b"\r\n"
                if scenario=="duplicate":
                    headers+=b"Content-Length: 1\r\n"
                if scenario=="chunked":
                    headers+=b"Transfer-Encoding: chunked\r\n"
                writer.write(b"HTTP/1.1 "+status+b"\r\n"+headers+b"\r\n"+response)
                await writer.drain()
            finally:
                writer.close()
        server=await asyncio.start_server(handler,"127.0.0.1",0)
        async with server:
            port=server.sockets[0].getsockname()[1]
            provider=LocalModelProgramPlanner(port=port,model="fixture",consent=True,timeout_sec=.05 if scenario=="timeout" else 2)
            if scenario=="ok":
                assert json.loads(await provider.propose("read fixture",CHOICES))=={"operations":["read"]}
            else:
                with pytest.raises(ToolError):
                    await provider.propose("read fixture",CHOICES)
            if scenario=="timeout":
                await asyncio.sleep(.25)
    asyncio.run(run())


def test_model_requires_explicit_consent() -> None:
    with pytest.raises(ToolError,match="consent"):
        LocalModelProgramPlanner(port=1,model="fixture")
    with pytest.raises(ToolError,match="configuration"):
        LocalModelProgramPlanner(port=0,model="fixture",consent=True)
