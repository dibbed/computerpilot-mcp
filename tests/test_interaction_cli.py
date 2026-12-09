"""Local CLI contract tests, including no implicit action approval."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.interaction.cli import CliPlan, execute, load_plan, main
from core.interaction.engine import InteractionEngine
from core.interaction.models import DriverObservation, UINode


class Driver:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0

    async def open(self, request: object) -> object:
        self.opened += 1
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="text", name="Source", text="fixture", provenance="dom"),))

    async def close(self, binding: object) -> None:
        self.closed += 1


def payload() -> dict:
    return {
        "surfaces": {"source": {"kind": "browser", "url": "https://example.test"}},
        "plan": {"steps": [{"kind": "read", "surface": "source", "locator": {"name": "Source"}, "output": "result"}]},
    }


def test_cli_read_and_close() -> None:
    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        result = await execute(engine, CliPlan.model_validate_json(json.dumps(payload())))
        assert result.outcome == "verified"
        assert result.reads[0].text == "fixture"
        assert driver.opened == driver.closed == 1

    asyncio.run(run())


def test_invalid_scope_before_open() -> None:
    data = payload()
    data["plan"]["steps"][0]["surface"] = "missing"
    with pytest.raises(ValidationError):
        CliPlan.model_validate_json(json.dumps(data))


def test_mutation_without_operator_never_opens() -> None:
    data = payload()
    data["plan"]["steps"].append({
        "kind": "act", "surface": "source", "locator": {"name": "Source"},
        "verb": "click", "expected": {"locator": {"name": "Done"}, "property": "text",
                                      "equals": {"kind": "literal", "text": "Done"}},
    })

    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        result = await execute(engine, CliPlan.model_validate_json(json.dumps(data)))
        assert result.outcome == "blocked"
        assert driver.opened == 0

    asyncio.run(run())


def test_cli_desktop_requires_explicit_opt_in(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = payload()
    data["surfaces"]["source"] = {
        "kind": "desktop_launch", "executable": r"C:\\Windows\\fixture.exe", "window_title": "Fixture",
    }
    path = tmp_path / "desktop.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["run", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "interaction_desktop_opt_in_required"


def test_bounded_input_and_redacted_invalid_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "plan.json"
    path.write_text("x" * (1024 * 1024 + 1), encoding="utf-8")
    with pytest.raises(ValueError):
        load_plan(path)
    path.write_text('{"secret":"not-for-output"}', encoding="utf-8")
    assert main(["run", str(path)]) == 2
    output = capsys.readouterr()
    assert "not-for-output" not in output.out + output.err
    assert json.loads(output.out)["reason"] == "interaction_invalid_plan"
