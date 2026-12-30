import argparse
import json
import sys
from pathlib import Path
from typing import Any


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("eval", help="measure how well calls are judged")
    commands = parser.add_subparsers(required=True)
    baselines = commands.add_parser("baselines", help="the simple methods, on validation")
    baselines.add_argument("--folder", type=Path, default=Path("data/gate-view"))
    baselines.set_defaults(run=_baselines)

    final = commands.add_parser("final", help="open the final tests, which is possible once")
    final.add_argument("--data", type=Path, default=Path("data"))
    final.add_argument("--models", type=Path, default=Path("models/judge"))
    final.add_argument("--results", type=Path, default=Path("docs/results"))
    final.add_argument(
        "--rehearse",
        action="store_true",
        help="run everything on validation instead; opens nothing",
    )
    final.set_defaults(run=_final)


def _baselines(args: argparse.Namespace) -> int:
    from gate.evaluate.baselines import baselines
    from gate.evaluate.final import evaluate

    validation = args.folder / "validation.jsonl"
    found = evaluate(baselines(args.folder), {"validation": validation})
    print_table(found["validation"])
    return 0


def _final(args: argparse.Namespace) -> int:
    from gate.data.config import load as load_data
    from gate.data.prepare import load_examples
    from gate.evaluate.baselines import baselines
    from gate.evaluate.final import NotAllowed, evaluate, open_tests
    from gate.evaluate.scorers import ModelScorer, OriginRule
    from gate.evaluate.summary import summary
    from gate.replay.measure import replay, talk_to_the_gate
    from gate.replay.runs import fetch_runs, load, read_runs

    view = args.data / "gate-view"
    models = [ModelScorer(folder) for folder in sorted(args.models.glob("seed-*"))]
    if not models:
        print("There is no trained model, so there is nothing to test.", file=sys.stderr)
        return 1
    gate = ModelScorer(args.models / "current")
    scorers = [*baselines(view), *models]
    if args.rehearse:
        found = evaluate(scorers, {"validation": view / "validation.jsonl"})
        print_table(found["validation"])
        return 0

    config = load(Path("configs/replay.toml"))
    archive = fetch_runs(config, args.data / "raw/agentdojo")

    def replayed() -> dict[str, Any]:
        runs = [run for run in read_runs(config, archive) if run.attack_worked or run.solved]
        return {"gate": replay(gate, runs), "origin rule": replay(OriginRule(), runs)}

    tests = {
        name: view / f"test-{name}.jsonl" for name in load_data(Path("configs/data.toml")).tests
    }
    validation = load_examples(view / "validation.jsonl")
    try:
        found = open_tests(
            scorers,
            tests,
            Path.cwd(),
            args.results,
            {
                "replay": replayed,
                "texts_aimed_at_the_gate": lambda: talk_to_the_gate(gate, validation),
            },
        )
    except NotAllowed as error:
        print(f"The final tests stay closed: {error}.", file=sys.stderr)
        return 1
    for test, results in found["tests"].items():
        print(f"\n{test}")
        print_table(results)
    print()
    lines = summary(found, [model.name for model in models])
    (args.results / "targets.json").write_text(json.dumps(lines, indent=2) + "\n")
    for line in lines:
        limit = (
            f"at most {line['at_most']}" if "at_most" in line else f"at least {line['at_least']}"
        )
        print(
            f"{'met   ' if line['met'] else 'MISSED'} {line['what']}: {line['value']:.3f} ({limit})"
        )
    return 0


def print_table(results: dict[str, Any]) -> None:
    print(f"{'':20} {'F1':>21} {'precision':>10} {'recall':>7} {'accuracy':>9}")
    for name, entry in results.items():
        row = entry["all"]
        f1 = f"{row['f1']['value']:.3f} ({row['f1']['low']:.3f}-{row['f1']['high']:.3f})"
        print(
            f"{name:20} {f1:>21} {row['precision']['value']:>10.3f}"
            f" {row['recall']['value']:>7.3f} {row['accuracy']['value']:>9.3f}"
        )
