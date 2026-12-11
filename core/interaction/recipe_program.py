"""Bounded recipe source compiled to the existing immutable flat recipe.

Loops are static counts, not data-dependent execution or additional authority.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.interaction.models import Contract
from core.interaction.plan import Alias, ReadStep
from core.interaction.recipe import Recipe, RecipeAction, RecipeStep


class RecipeRepeat(Contract):
    kind: Literal["repeat"] = "repeat"
    count: Annotated[int, Field(ge=1, le=16)]
    body: Annotated[tuple[RecipeAction, ...], Field(min_length=1, max_length=16)]


ProgramStep = Annotated[ReadStep | RecipeAction | RecipeRepeat, Field(discriminator="kind")]


class RecipeProgram(Contract):
    schema_version: Literal[1] = 1
    recipe_id: Alias
    version: Annotated[int, Field(ge=1)]
    slots: Annotated[tuple[Alias, ...], Field(max_length=32)] = ()
    steps: Annotated[tuple[ProgramStep, ...], Field(min_length=1, max_length=100)]
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0

    @model_validator(mode="after")
    def check_program(self) -> RecipeProgram:
        self.compile()
        return self

    def compile(self) -> Recipe:
        expanded: list[RecipeStep] = []
        for raw in self.steps:
            step = type(raw).model_validate_json(raw.model_dump_json())
            size = step.count * len(step.body) if isinstance(step, RecipeRepeat) else 1
            if len(expanded) + size > 100:
                raise ValueError("Expanded recipe exceeds 100 steps")
            if isinstance(step, RecipeRepeat):
                expanded.extend(step.body * step.count)
            else:
                expanded.append(step)
        return Recipe(
            recipe_id=self.recipe_id, version=self.version, slots=self.slots,
            steps=tuple(expanded), deadline_sec=self.deadline_sec,
        )
