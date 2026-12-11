"""Run a real model proposal and a durable cross-app task on native fixtures."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from interaction_local_model_fixture import local_model

from core.interaction.goal_program import OperationChoice


@pytest.mark.skipif(os.name!="nt" or not os.getenv("CP_TEST_LOCAL_MODEL_SERVER"),reason="Explicit pinned local model fixture required")
def test_real_model_proposes_typed_operations(tmp_path: Path) -> None:
    choices=(
        OperationChoice(operation="read-source",requires=(),required=True),
        OperationChoice(operation="fill-editor",requires=("read-source",),required=True),
        OperationChoice(operation="save-editor",requires=("fill-editor",),required=True),
        OperationChoice(operation="inspect-unrelated",requires=(),required=False),
    )
    with local_model(tmp_path/"model") as (provider,info,_):
        start=time.monotonic()
        result=asyncio.run(provider.propose(
            "Read the source text, fill the editor with it, then save. Do not inspect unrelated data.",choices,
        ))
        elapsed=time.monotonic()-start
        assert json.loads(result)=={"operations":["read-source","fill-editor","save-editor"]},result
        info["proposal_ms"]=elapsed*1000
        info["operations"]=json.loads(result)["operations"]
    assert info["cleanup"]
    (tmp_path/"model-evidence.json").write_text(json.dumps(info,indent=2),encoding="utf-8")
