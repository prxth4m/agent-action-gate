import argparse
import logging
from pathlib import Path
from statistics import mean
from typing import Any


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("model", help="train the model of the judge (needs setup-train)")
    commands = parser.add_subparsers(required=True)
    compare = commands.add_parser("compare", help="train all variants and compare on validation")
    compare.set_defaults(run=_compare)
    build = commands.add_parser("build", help="package the chosen variant for the gate")
    build.add_argument("--variant", default="main")
    build.set_defaults(run=_build)
    for command in (compare, build):
        command.add_argument("--config", type=Path, default=Path("configs/model.toml"))
        command.add_argument("--data", type=Path, default=Path("data/gate-view"))
        command.add_argument("--models", type=Path, default=Path("models"))
        command.add_argument("--runs", type=Path, default=Path("runs"))
        command.add_argument("--device", choices=("cuda", "cpu"), default="cuda")


def _build(args: argparse.Namespace) -> int:
    from gate.model.build import build
    from gate.model.config import load
    from gate.model.export import write_results

    config = load(args.config)
    results = build(config, args.variant, args.data, args.models, args.runs, device=args.device)
    write_results(results, Path("docs/results/model-on-validation.json"))
    for name, seed in results["seeds"].items():
        chosen = seed[seed["chosen"]]
        print(
            f"{name}: F1 {chosen['f1']:.3f}, {chosen['milliseconds']['p95']} ms (p95),"
            f" allow below {seed['allow']:.3f}, block from {seed['block']:.3f}"
        )
    print(f"The gate runs {results['gate_runs']} (models/judge/current).")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from gate.model.compare import compare
    from gate.model.config import load
    from gate.model.export import write_results

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    results = compare(
        load(args.config), args.data, args.models / "base", args.runs, device=args.device
    )
    write_results(results, Path("docs/results/variants-on-validation.json"))
    print(f"{'':18} {'F1':>6} {'reworded':>9} {'asb':>6} {'agentalign':>11}")
    for name, entry in results.items():
        f1 = mean(seed["f1"] for seed in entry["seeds"])
        reworded = mean(seed["f1_without_usual_wording"] for seed in entry["seeds"])
        ranking = entry["ranking_of_a_source_not_trained_on"]
        print(
            f"{name:18} {f1:6.3f} {reworded:9.3f} {ranking['asb']:6.3f}"
            f" {ranking['agentalign']:11.3f}"
        )
    return 0
