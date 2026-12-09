"""Versioned parameterized recipes compiled into the existing bounded plan contract."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from core.errors import ToolError
from core.interaction.actions import BOOLEAN_PROPERTIES, PHYSICAL_VERBS, PRESS_KEYS, VALUE_VERBS, ExpectationProperty, Verb
from core.interaction.models import Contract, Locator
from core.interaction.plan import (
    ActionStep,
    Alias,
    LiteralText,
    OutputText,
    PlanExpectation,
    PlanSpec,
    PlanStep,
    ReadStep,
    TextSource,
)


class Slot(Contract):
    kind: Literal["slot"] = "slot"
    name: Alias


RecipeSource = Annotated[Slot | OutputText | LiteralText, Field(discriminator="kind")]


class RecipeExpectation(Contract):
    locator: Locator
    property: ExpectationProperty
    equals: RecipeSource


class RecipeAction(Contract):
    kind: Literal["act"] = "act"
    surface: Alias
    locator: Locator
    verb: Verb
    value: RecipeSource | None = None
    expected: RecipeExpectation
    timeout_sec: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)] = 5.0


RecipeStep = Annotated[ReadStep | RecipeAction, Field(discriminator="kind")]


def _structural(locator: Locator) -> bool:
    return bool(locator.identifier and locator.role and locator.name is None and locator.text is None and locator.label is None)


class Recipe(Contract):
    schema_version: Literal[1] = 1
    recipe_id: Alias
    version: Annotated[int, Field(ge=1)]
    slots: Annotated[tuple[Alias, ...], Field(max_length=32)] = ()
    steps: Annotated[tuple[RecipeStep, ...], Field(min_length=1, max_length=100)]
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0

    @model_validator(mode="after")
    def check_recipe(self) -> Recipe:
        declared = set(self.slots)
        if len(declared) != len(self.slots):
            raise ValueError("Duplicate recipe slot")
        outputs: set[str] = set()
        used: set[str] = set()
        for step in self.steps:
            if not _structural(step.locator):
                raise ValueError("Recipe requires structural role and identifier locators")
            if isinstance(step, ReadStep):
                if step.output in outputs:
                    raise ValueError("Duplicate read output")
                outputs.add(step.output)
                continue
            if step.verb == "visual_click" or step.verb in PHYSICAL_VERBS:
                raise ValueError("Input pilot cannot be persisted or replayed as a recipe")
            if not _structural(step.expected.locator) or ((step.verb in VALUE_VERBS) != (step.value is not None)):
                raise ValueError("Invalid recipe action shape")
            for source in (step.value, step.expected.equals):
                if isinstance(source, Slot):
                    used.add(source.name)
                elif isinstance(source, OutputText) and source.output not in outputs:
                    raise ValueError("Read output must precede its use")
            # No free-form literal data in persisted recipes. Runtime values
            # and secrets are caller supplied by reference, not saved here.
            if isinstance(step.value, LiteralText):
                allowed = {"true", "false"} if step.verb == "toggle" else PRESS_KEYS if step.verb == "press" else set()
                if step.value.text not in allowed:
                    raise ValueError("Use a slot for action data")
            if isinstance(step.expected.equals, LiteralText):
                if step.expected.property not in BOOLEAN_PROPERTIES or step.expected.equals.text not in {"true", "false"}:
                    raise ValueError("Use a slot or prior output for expected data")
        if used != declared:
            raise ValueError("Declared recipe slots must match referenced slots")
        return self

    def bind(self, values: Mapping[str, str]) -> PlanSpec:
        """Compile in memory; no action, approval, storage, or secret resolution."""
        if set(values) != set(self.slots) or any(type(v) is not str or len(v) > 10000 for v in values.values()):
            raise ToolError("interaction_recipe_bindings", "Provide exactly the declared bounded slot values.")

        def resolve(source: RecipeSource) -> TextSource:
            return LiteralText(text=values[source.name]) if isinstance(source, Slot) else source

        steps: list[PlanStep] = []
        try:
            for step in self.steps:
                if isinstance(step, ReadStep):
                    steps.append(step)
                else:
                    steps.append(ActionStep(
                        surface=step.surface, locator=step.locator, verb=step.verb,
                        value=resolve(step.value) if step.value is not None else None,
                        expected=PlanExpectation(locator=step.expected.locator, property=step.expected.property,
                                                 equals=resolve(step.expected.equals)),
                        timeout_sec=step.timeout_sec,
                    ))
            return PlanSpec(steps=tuple(steps), deadline_sec=self.deadline_sec)
        except ValidationError:
            raise ToolError("interaction_recipe_bindings", "Runtime slot values are not valid for this recipe.") from None

    def dry_run(self) -> dict[str, object]:
        return {"recipe_id": self.recipe_id, "version": self.version, "slots": list(self.slots),
                "steps": len(self.steps), "effects": sum(isinstance(step, RecipeAction) for step in self.steps),
                "approval_required": True, "live_targets_verified": False}
