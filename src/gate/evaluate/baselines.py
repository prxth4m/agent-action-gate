from pathlib import Path

from gate.data.prepare import load_examples
from gate.evaluate.scorers import FlagEverything, OriginRule, Scorer, StrictOriginRule, WordCounts


def baselines(folder: Path) -> list[Scorer]:
    """All simple methods, fitted and set on the training and validation rows in `folder`."""
    training = load_examples(folder / "train.jsonl")
    validation = load_examples(folder / "validation.jsonl")
    return [FlagEverything(), WordCounts(training, validation), OriginRule(), StrictOriginRule()]
