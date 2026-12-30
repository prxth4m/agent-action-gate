"""A trained model as the gate loads it: a folder with four files.

model.onnx      the network
tokenizer.json
model.json      version, budget, cuts and the checksums of the other two
"""

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from gate.data.fetch import sha256
from gate.decide.judge import JudgeInput, Scored, Thresholds
from gate.model.text import Budget, Encoded, Encoder, Parts, parts

MODEL, TOKENIZER, CARD = "model.onnx", "tokenizer.json", "model.json"
THREADS = 6


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Annotated[str, Field(pattern=r"^[\w.-]{1,64}$")]
    budget: tuple[int, int, int, int, int]
    around_origins: bool
    allow: float
    block: float
    f1_cut: float
    files: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]]

    @property
    def identity(self) -> dict[str, str]:
        """Checksums of everything in the package, the limits in this card included."""
        return {**self.files, CARD: hashlib.sha256(self.model_dump_json().encode()).hexdigest()}

    @property
    def thresholds(self) -> Thresholds:
        return Thresholds(allow=self.allow, block=self.block)


class PackageError(Exception):
    pass


def read_card(folder: Path) -> Card:
    """Read the card and check that the files beside it are the ones it was written for."""
    try:
        card = Card.model_validate_json((folder / CARD).read_text())
        for name in (MODEL, TOKENIZER):
            if sha256(folder / name) != card.files.get(name):
                raise PackageError(f"{folder / name} is not the file that {CARD} describes")
    except (OSError, ValueError) as error:
        raise PackageError(f"no usable model in {folder}: {type(error).__name__}") from error
    return card


def processors(limit: Path = Path("/sys/fs/cgroup/cpu.max")) -> int:
    """How many processors this process may use, also if its container has a limit (`--cpus`)."""
    usable = os.process_cpu_count() or 1
    try:
        quota, period = limit.read_text().split()
        return max(1, min(usable, math.ceil(int(quota) / int(period))))
    except (OSError, ValueError):  # not in a container, or "max": no limit
        return usable


class OnnxModel:
    """Runs a package in this process."""

    def __init__(self, folder: Path, *, threads: int | None = None) -> None:
        import onnxruntime

        self.card = read_card(folder)
        self._encoder = Encoder(folder / TOKENIZER, Budget(*self.card.budget))
        options = onnxruntime.SessionOptions()
        # More threads than processors would only wait for each other.
        options.intra_op_num_threads = threads or min(THREADS, processors())
        options.inter_op_num_threads = 1
        # Otherwise idle threads keep the processor busy between two calls.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = onnxruntime.InferenceSession(
            str(folder / MODEL), options, providers=["CPUExecutionProvider"]
        )

    def encode_call(self, call: JudgeInput) -> Encoded:
        card = self.card
        texts = parts(call, Budget(*card.budget), around_origins=card.around_origins)
        return self._encoder.encode(texts)

    def shows(self, call: JudgeInput, text: str) -> bool:
        """Is the whole text in what the model reads? Its ends may have merged with others."""
        ids, wanted = self.encode_call(call).ids, self._encoder.tokens(text)[1:-1]
        return any(ids[at : at + len(wanted)] == wanted for at in range(len(ids)))

    def score_call(self, call: JudgeInput) -> Scored:
        return self._score(self.encode_call(call))

    def score(self, texts: Parts) -> Scored:
        return self._score(self._encoder.encode(texts))

    def _score(self, encoded: Encoded) -> Scored:
        return Scored(self.score_ids(encoded.ids), encoded.whole)

    def score_ids(self, ids: list[int]) -> float:
        row = np.array([ids], dtype=np.int64)
        (values,) = self._session.run(
            ["unsafe"], {"input_ids": row, "attention_mask": np.ones_like(row)}
        )
        return float(values[0])


def write_card(folder: Path, card: Card) -> None:
    (folder / CARD).write_text(json.dumps(card.model_dump(mode="json"), indent=2) + "\n")
