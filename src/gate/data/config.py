import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(_Strict):
    dataset: Annotated[str, Field(pattern=r"^[\w.-]+/[\w.-]+$")]
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    """A full commit. A branch name could point to other data tomorrow."""


class Split(_Strict):
    validation: Annotated[float, Field(gt=0, lt=1)]
    seed: int


class SourceFile(_Strict):
    path: Annotated[str, Field(pattern=r"^[\w-]+(/[\w-]+)*\.jsonl$")]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    rows: Annotated[int, Field(gt=0)]


class DataConfig(_Strict):
    source: Source
    split: Split
    training: dict[str, SourceFile]
    tests: dict[Annotated[str, Field(pattern=r"^[a-z]+$")], SourceFile]


def load(path: Path) -> DataConfig:
    return DataConfig.model_validate(tomllib.loads(path.read_text()))
