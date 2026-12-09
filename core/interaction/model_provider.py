"""Opt-in local model proposal provider. The model never owns native authority.

Only an explicit loopback endpoint receives the operator's bounded goal and
authorized operation aliases/dependencies. No raw UI tree, slot values,
credentials, shell, tool calls, remote fallback, or implicit approval.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from core.errors import ToolError
from core.interaction.goal_program import GoalProposal, OperationChoice

_MAX_HEADER = 16_384
_MAX_RESPONSE = 65_536
_MAX_REQUEST = 65_536


class LocalModelProgramPlanner:
    def __init__(
        self, *, port: int, model: str, consent: bool = False, timeout_sec: float = 20.0, api_key: str | None = None,
    ) -> None:
        if consent is not True:
            raise ToolError("interaction_model_consent", "Local model use requires explicit operator consent.")
        if (
            type(port) is not int or not 1 <= port <= 65535
            or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", model)
            or not 0 < timeout_sec <= 60
            or (api_key is not None and not re.fullmatch(r"[A-Za-z0-9._~-]{1,256}", api_key))
        ):
            raise ToolError("interaction_model_config", "Invalid bounded local model configuration.")
        self.port, self.model, self.timeout_sec = port, model, timeout_sec
        self._api_key = api_key

    def _request(self, goal: str, choices: tuple[OperationChoice, ...]) -> bytes:
        if not 1 <= len(goal) <= 2000 or not 1 <= len(choices) <= 64:
            raise ToolError("interaction_model_budget", "Model proposal request exceeds its budget.")
        # The schema constrains syntax; the independent plan compiler still
        # validates required operations, ordering, live surfaces and effects.
        aliases = [choice.operation for choice in choices]
        schema = {
            "type": "object", "properties": {
                "operations": {"type": "array", "items": {"enum": aliases}, "minItems": 1, "maxItems": 16},
            }, "required": ["operations"], "additionalProperties": False,
        }
        request = {
            "model": self.model, "temperature": 0, "max_tokens": 512, "stream": False,
            "response_format": {"type": "json_schema", "json_schema": {"name": "goal_proposal", "strict": True, "schema": schema}},
            "messages": [
                {"role": "system", "content": (
                    "Choose operations from the supplied catalog to fulfill the goal. "
                    "Return only a JSON object with an operations array of exact aliases. "
                    "Include each required operation once, in prerequisite order. "
                    "Include optional operations only if needed. Never invent aliases or instructions."
                )},
                {"role": "user", "content": json.dumps({
                    "goal": goal, "catalog": [choice.model_dump(mode="json") for choice in choices],
                }, ensure_ascii=False, separators=(",", ":"))},
            ],
        }
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > _MAX_REQUEST:
            raise ToolError("interaction_model_budget", "Model request exceeds its byte budget.")
        return body

    @staticmethod
    def _length(header: bytes) -> int:
        # Deliberately support only bounded, non-streaming identity-encoded
        # responses. No redirects, compression, upgrade or chunked fallback.
        lines = header[:-4].split(b"\r\n")
        if not lines or not re.fullmatch(rb"HTTP/1\.[01] 200(?: [\x20-\x7e]*)?", lines[0]):
            raise ToolError("interaction_model_response", "Local model returned a non-success status.")
        headers: dict[bytes, bytes] = {}
        for line in lines[1:]:
            name, sep, value = line.partition(b":")
            name = name.lower()
            if not sep or not re.fullmatch(rb"[a-z0-9-]+", name):
                raise ToolError("interaction_model_response", "Invalid local model response header.")
            if name in headers and name in {b"content-length", b"transfer-encoding", b"content-encoding", b"content-type"}:
                raise ToolError("interaction_model_response", "Ambiguous local model response header.")
            headers[name] = value.strip()
        length = headers.get(b"content-length", b"")
        if (
            b"transfer-encoding" in headers or headers.get(b"content-encoding", b"identity").lower() != b"identity"
            or not re.fullmatch(rb"[0-9]{1,6}", length)
            or headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower() != b"application/json"
        ):
            raise ToolError("interaction_model_response", "Local model requires a bounded non-streaming JSON response.")
        size = int(length)
        if not 1 <= size <= _MAX_RESPONSE:
            raise ToolError("interaction_model_budget", "Local model response exceeds its byte budget.")
        return size

    @staticmethod
    def _proposal(raw: bytes) -> bytes:
        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            value: dict[str, Any] = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("Duplicate JSON field")
                value[key] = item
            return value
        try:
            envelope: Any = json.loads(raw, object_pairs_hook=unique)
            choices = envelope["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError
            choice = choices[0]
            message = choice["message"]
            if (
                choice["finish_reason"] != "stop" or message["role"] != "assistant"
                or message.get("tool_calls") or message.get("function_call")
            ):
                raise ValueError
            content = message["content"]
            if type(content) is not str:
                raise ValueError
            payload = content.encode("utf-8")
            if not 1 <= len(payload) <= 8192:
                raise ValueError
            # Re-serialize the strict proposal contract, not arbitrary model
            # text or metadata. Scope/order is checked by compile_program.
            return GoalProposal.model_validate(json.loads(payload, object_pairs_hook=unique)).model_dump_json().encode("utf-8")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ToolError("interaction_model_response", "Local model returned an invalid proposal.") from None

    async def propose(self, goal: str, choices: tuple[OperationChoice, ...]) -> bytes:
        body = self._request(goal, choices)
        writer: asyncio.StreamWriter | None = None
        try:
            async with asyncio.timeout(self.timeout_sec):
                reader, writer = await asyncio.open_connection("127.0.0.1", self.port, limit=_MAX_HEADER)
                auth = "" if self._api_key is None else f"Authorization: Bearer {self._api_key}\r\n"
                writer.write(
                    (f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n{auth}"
                     f"Content-Type: application/json\r\nAccept: application/json\r\n"
                     f"Accept-Encoding: identity\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n").encode("ascii") + body,
                )
                await writer.drain()
                header = await reader.readuntil(b"\r\n\r\n")
                if len(header) > _MAX_HEADER:
                    raise ToolError("interaction_model_budget", "Local model header exceeds its byte budget.")
                raw = await reader.readexactly(self._length(header))
                return self._proposal(raw)
        except (TimeoutError, asyncio.TimeoutError):
            raise ToolError("interaction_model_timeout", "Local model proposal exceeded the deadline.") from None
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise ToolError("interaction_model_unavailable", "Local model connection or response was unavailable.") from None
        finally:
            if writer is not None:
                # Close without waiting for an untrusted listener to respond.
                writer.close()
