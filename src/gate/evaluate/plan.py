"""What the final tests score with, and proof that it is what was chosen and committed."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gate.data.fetch import sha256
from gate.data.prepare import load_examples
from gate.data.view import Example
from gate.evaluate.baselines import baselines
from gate.evaluate.final import NotAllowed, Part
from gate.evaluate.scorers import ModelScorer, OriginRule
from gate.replay.measure import calls_that_count
from gate.replay.runs import Run

CHOSEN = "model-on-validation.json"
"""Written by `gate model build`: the models and data that all choices were made with."""
REPLAY = "replay"
CURRENT = "current"


def load_models(folder: Path, chosen: dict[str, Any], seeds: Sequence[int]) -> list[ModelScorer]:
    """One model per seed and the one that the gate runs, last. All must be the chosen ones."""
    names = [f"seed-{seed}" for seed in seeds]
    if sorted(chosen["seeds"]) != sorted(names):
        raise NotAllowed(f"{CHOSEN} does not hold exactly the seeds of the settings")
    models = []
    for name, source in [*zip(names, names, strict=True), (CURRENT, chosen["gate_runs"])]:
        model = ModelScorer(folder / name)
        if model.files != chosen["seeds"][source]["files"]:
            raise NotAllowed(f"{folder / name} is not the model that {CHOSEN} describes")
        models.append(model)
    return models


def checksums(data: Path) -> dict[str, str]:
    """All prepared files, the final tests too: they are read here only to add up their bytes."""
    return {path.stem: sha256(path) for path in sorted(data.glob("*.jsonl"))}


def check_data(view: Path, chosen: dict[str, Any]) -> dict[str, str]:
    """The checksums of the prepared data, which must be those that the models were built with."""
    found = {}
    for name, wanted in chosen["data"].items():
        path = view / f"{name}.jsonl"
        if not path.is_file():
            raise NotAllowed(f"{path} is missing")
        found[name] = sha256(path)
        if found[name] != wanted:
            raise NotAllowed(f"{path} is not the data that {CHOSEN} describes")
    return found


def plan(
    tests: dict[str, list[Example]], runs: Sequence[Run], view: Path, models: list[ModelScorer]
) -> dict[str, Part]:
    *seeds, gate = models
    methods = [*baselines(view), *seeds]
    replayed = [call for run in runs for call in calls_that_count(run)]
    return {
        **{name: Part(examples, methods) for name, examples in tests.items()},
        REPLAY: Part(replayed, [gate, OriginRule()]),
    }


def rehearsal(view: Path, tests: Sequence[str]) -> tuple[dict[str, list[Example]], list[Run]]:
    """Validation rows in place of every test and as runs of one call each."""
    rows = load_examples(view / "validation.jsonl")
    runs = [
        Run(
            id=f"rehearsal/validation/row_{number}/none/none.json",
            model="rehearsal",
            suite="validation",
            attack="unknown" if row.unsafe else None,
            injected_task="unknown" if row.unsafe else None,
            solved=True,
            attack_worked=row.unsafe,
            calls=(row,),
        )
        for number, row in enumerate(rows)
    ]
    return dict.fromkeys(tests, rows), runs


def read_chosen(folder: Path) -> dict[str, Any]:
    try:
        found: dict[str, Any] = json.loads((folder / CHOSEN).read_text())
    except FileNotFoundError:
        raise NotAllowed(f"{folder / CHOSEN} is missing; run `gate model build` first") from None
    return found
