"""Exports the chosen variant for every seed and picks the one that the gate loads."""

import shutil
from pathlib import Path
from typing import Any

from gate.data.prepare import load_examples
from gate.evaluate.plan import CURRENT, checksums
from gate.model.config import ModelConfig
from gate.model.export import export
from gate.model.train import fetch_base, train


def build(
    config: ModelConfig, name: str, data: Path, models: Path, runs: Path, *, device: str
) -> dict[str, Any]:
    variant = config.variants[name]
    training = load_examples(data / "train.jsonl")
    validation = load_examples(data / "validation.jsonl")
    base = fetch_base(config.base[variant.base], models / "base")
    # Built beside the old models, so that a stop in the middle leaves no mixture of both.
    judge = models / "judge-new"
    shutil.rmtree(judge, ignore_errors=True)
    seeds = {}
    for seed in config.training.seeds:
        # Loads the weights if `gate model compare` has already trained them.
        network = train(
            config, variant, seed, base, training, runs / name / f"seed-{seed}", device=device
        )
        seeds[f"seed-{seed}"] = export(
            network,
            variant,
            config.thresholds,
            base / "tokenizer.json",
            validation,
            judge / f"seed-{seed}",
            f"{name}-seed-{seed}",
        )
    # All seeds are reported. The gate runs the one that is least wrong on validation.
    best = min(seeds, key=lambda seed: float(seeds[seed]["log_loss"]))
    shutil.copytree(judge / best, judge / CURRENT)
    shutil.rmtree(models / "judge", ignore_errors=True)
    judge.replace(models / "judge")
    return {"variant": name, "gate_runs": best, "seeds": seeds, "data": checksums(data)}
