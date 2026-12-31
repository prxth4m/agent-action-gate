import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from gate.model.text import Budget

Share = Annotated[float, Field(ge=0, lt=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Base(_Strict):
    repository: Annotated[str, Field(pattern=r"^[\w.-]+/[\w.-]+$")]
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    step_tokens: Annotated[int, Field(ge=1024)]
    """Tokens that fit on the graphics card at once. Larger batches are processed in pieces."""
    files: dict[
        Annotated[str, Field(pattern=r"^[\w-]+\.(json|bin)$")],
        Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")],
    ]


class Training(_Strict):
    seeds: Annotated[list[int], Field(min_length=1)]
    epochs: Annotated[int, Field(gt=0)]
    batch_size: Annotated[int, Field(gt=0)]
    learning_rate: Annotated[float, Field(gt=0)]
    weight_decay: Annotated[float, Field(ge=0)]
    warmup: Share
    dropout: Share
    helper_weight: Annotated[float, Field(ge=0)]
    attack_wording: list[Annotated[str, Field(min_length=10)]]
    """Sentences with which the attacks in the training data always begin."""


class ThresholdRule(_Strict):
    unsafe_allowed: Share
    safe_blocked: Share


class Variant(_Strict):
    base: str = "32m"
    around_origins: bool = True
    length_factor: Literal[1, 2] = 1
    helpers: bool = True
    wording_removed: Annotated[float, Field(ge=0, le=1)] = 0
    """Share of the attacks that lose their usual first sentence in training."""

    @property
    def budget(self) -> Budget:
        return Budget().scaled(self.length_factor)


class ModelConfig(_Strict):
    base: dict[Annotated[str, Field(pattern=r"^\w+$")], Base]
    training: Training
    thresholds: ThresholdRule
    variants: dict[Annotated[str, Field(pattern=r"^[\w-]+$")], Variant]

    @model_validator(mode="after")
    def _bases_exist(self) -> "ModelConfig":
        for name, variant in self.variants.items():
            if variant.base not in self.base:
                raise ValueError(f"variant {name}: unknown base {variant.base}")
        return self


def load(path: Path) -> ModelConfig:
    return ModelConfig.model_validate(tomllib.loads(path.read_text()))
