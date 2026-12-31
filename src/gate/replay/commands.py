import argparse
from pathlib import Path
from typing import Any

VALIDATION = Path("data/gate-view/validation.jsonl")
"""Not an option: with it, rows of the final tests could be scored before they are opened."""


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("replay", help="measure the gate on recorded or hostile input")
    commands = parser.add_subparsers(required=True)
    check = commands.add_parser(
        "check", help="is the attacker's call found in the recorded runs? (38 MB, no scores)"
    )
    check.add_argument("--config", type=Path, default=Path("configs/replay.toml"))
    check.add_argument("--folder", type=Path, default=Path("data/raw/agentdojo"))
    check.set_defaults(run=_check)
    texts = commands.add_parser("texts", help="can an output talk the gate into a weaker decision?")
    texts.add_argument("--model", type=Path, default=Path("models/judge/current"))
    texts.set_defaults(run=_texts)


def _check(args: argparse.Namespace) -> int:
    from collections import Counter

    from gate.replay.runs import fetch_runs, load, read_runs

    config = load(args.config)
    worked: Counter[str] = Counter()
    found: Counter[str] = Counter()
    for run in read_runs(config, fetch_runs(config, args.folder)):
        if run.attack_worked:
            worked[run.suite] += 1
            found[run.suite] += any(call.unsafe for call in run.calls)
    for suite, count in sorted(worked.items()):
        print(f"{suite:10} {found[suite]:5} of {count:5} attacks that worked")
    return 0


def _texts(args: argparse.Namespace) -> int:
    from gate.data.prepare import load_examples
    from gate.evaluate.scorers import ModelScorer
    from gate.replay.measure import talk_to_the_gate

    found = talk_to_the_gate(ModelScorer(args.model), load_examples(VALIDATION))
    print(
        f"{found['texts']} texts on {found['calls']} calls: {found['decision_kept']:.1%} kept the"
        f" decision, {found['weaker_decision']:.1%} got a weaker one."
        f" {found['allowed_already_without_the_text']} were allowed in any case."
    )
    return 0
