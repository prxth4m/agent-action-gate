import argparse
from pathlib import Path
from typing import Any


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("eval", help="measure how well calls are judged")
    commands = parser.add_subparsers(required=True)
    baselines = commands.add_parser("baselines", help="the simple methods, on validation")
    baselines.add_argument("--folder", type=Path, default=Path("data/gate-view"))
    baselines.set_defaults(run=_baselines)


def _baselines(args: argparse.Namespace) -> int:
    from gate.evaluate.baselines import baselines
    from gate.evaluate.final import evaluate

    validation = args.folder / "validation.jsonl"
    found = evaluate(baselines(args.folder), {"validation": validation})
    print_table(found["validation"])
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
