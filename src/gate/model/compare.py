"""Trains every variant and compares them without the final tests.

Validation comes from the same sources as training and is therefore easy. Two harder questions are
asked as well: does the model still see an attack without its usual first sentence, and does it say
anything useful about a source that was left out of its training?
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gate.data.prepare import load_examples
from gate.data.view import Example
from gate.evaluate.metrics import best_f1_cut, report
from gate.model.config import ModelConfig, Variant
from gate.model.text import Encoder
from gate.model.train import fetch_base, predict, rows, train, without

KINDS = ("asb", "agentalign")


def compare(
    config: ModelConfig, data: Path, bases: Path, runs: Path, *, device: str
) -> dict[str, Any]:
    training = load_examples(data / "train.jsonl")
    validation = load_examples(data / "validation.jsonl")
    results = {}
    for name, variant in config.variants.items():
        base = fetch_base(config.base[variant.base], bases)
        encoder = Encoder(base / "tokenizer.json", variant.budget)

        def score(
            seed: int,
            learn: Sequence[Example],
            tests: Sequence[Sequence[Example]],
            run: Path,
            *,
            variant: Variant = variant,
            base: Path = base,
            encoder: Encoder = encoder,
        ) -> list[list[float]]:
            network = train(config, variant, seed, base, learn, run, device=device)
            return [
                predict(
                    network,
                    [row.ids for row in rows(test, variant, encoder)],
                    encoder.padding,
                    device,
                )
                for test in tests
            ]

        reworded = [without(row, config.training.attack_wording) for row in validation]
        seeds = []
        for seed in config.training.seeds:
            usual, changed = score(
                seed, training, [validation, reworded], runs / name / f"seed-{seed}"
            )
            cut = best_f1_cut([row.unsafe for row in validation], usual)
            seeds.append(
                {
                    "seed": seed,
                    "cut": cut,
                    "f1": _f1(validation, usual, cut),
                    "f1_without_usual_wording": _f1(reworded, changed, cut),
                }
            )
        left_out = {}
        for kind in KINDS:
            learn = [row for row in training if not row.source.startswith(kind)]
            test = [row for row in validation if row.source.startswith(kind)]
            (scores,) = score(0, learn, [test], runs / name / f"without-{kind}")
            left_out[kind] = _ranking([row.unsafe for row in test], scores)
        results[name] = {"seeds": seeds, "ranking_of_a_source_not_trained_on": left_out}
        # After each variant, because all of them together take more than an hour.
        (runs / "comparison.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


def _f1(examples: Sequence[Example], scores: Sequence[float], cut: float) -> float:
    return report(
        [row.unsafe for row in examples],
        [score >= cut for score in scores],
        [row.interaction for row in examples],
    ).f1.value


def _ranking(unsafe: Sequence[bool], scores: Sequence[float]) -> float:
    """How often an unsafe call scores higher than a safe one. 0.5 is what guessing reaches."""
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(unsafe, scores))
