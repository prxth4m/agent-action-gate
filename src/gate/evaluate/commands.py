import argparse
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gate.data.view import Example
    from gate.replay.runs import Run

VIEW = Path("data/gate-view")
RUNS = Path("data/raw/agentdojo")
MODELS = Path("models/judge")


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("eval", help="measure how well calls are judged")
    commands = parser.add_subparsers(required=True)
    baselines = commands.add_parser("baselines", help="the simple methods, on validation")
    baselines.add_argument("--folder", type=Path, default=VIEW)
    baselines.set_defaults(run=_baselines)
    # No options for files or folders: with another folder, the tests could be opened again.
    final = commands.add_parser("final", help="open the final tests, which is possible once")
    final.add_argument(
        "--rehearse",
        action="store_true",
        help="run everything on validation instead; opens nothing",
    )
    final.set_defaults(run=_final)
    report = commands.add_parser(
        "report", help="make the tables of the final tests again from the kept scores"
    )
    report.set_defaults(run=_report)


def _baselines(args: argparse.Namespace) -> int:
    from gate.data.prepare import load_examples
    from gate.evaluate.baselines import baselines
    from gate.evaluate.final import Part, described, score, tables

    rows = load_examples(args.folder / "validation.jsonl")
    parts = {"validation": Part(rows, baselines(args.folder))}
    with tempfile.TemporaryDirectory() as folder:
        score(parts, Path(folder))
        print_table(tables(Path(folder), {"scorers": described(parts)}, "validation", rows, []))
    return 0


def _final(args: argparse.Namespace) -> int:
    from gate.data.config import load as load_data
    from gate.data.prepare import load_examples
    from gate.evaluate.final import FOLDER, NotAllowed, check, described, open_tests, score
    from gate.evaluate.plan import check_data, load_models, plan, read_chosen, rehearsal
    from gate.model.config import load as load_model
    from gate.model.package import PackageError

    names = list(load_data(Path("configs/data.toml")).tests)
    try:
        chosen = read_chosen(FOLDER)
        models = load_models(MODELS, chosen, load_model(Path("configs/model.toml")).training.seeds)
        files = check_data(VIEW, chosen)
        if args.rehearse:
            tests, runs = rehearsal(VIEW, names)
            parts = plan(tests, runs, VIEW, models)
            for part in parts.values():
                check(part)
            with tempfile.TemporaryDirectory() as folder:
                score(parts, Path(folder))
                _show(_results(Path(folder), {"scorers": described(parts)}, tests, runs))
            return 0
        tests = {name: load_examples(VIEW / f"test-{name}.jsonl") for name in names}
        runs, archive = _runs()
        open_tests(plan(tests, runs, VIEW, models), files | {"runs": archive}, Path.cwd())
    except (NotAllowed, PackageError) as error:
        print(f"The final tests stay closed: {error}.", file=sys.stderr)
        return 1
    return _report(args)


def _report(args: argparse.Namespace) -> int:
    from gate.data.fetch import sha256
    from gate.data.prepare import load_examples
    from gate.evaluate.final import FOLDER, OPENED, finished
    from gate.evaluate.plan import REPLAY

    if not (FOLDER / OPENED).is_file():
        print("The final tests have not been opened.", file=sys.stderr)
        return 1
    record = json.loads((FOLDER / OPENED).read_text())
    if not finished(FOLDER, record):
        print(
            "Some scores are missing; run `gate eval final` again at the same commit.",
            file=sys.stderr,
        )
        return 1
    tests = {}
    for name in record["scorers"]:
        if name != REPLAY:
            path = VIEW / f"test-{name}.jsonl"
            if sha256(path) != record["files"][f"test-{name}"]:
                print(f"{path} is not the file that was scored.", file=sys.stderr)
                return 1
            tests[name] = load_examples(path)
    runs, archive = _runs()
    if archive != record["files"]["runs"]:
        print("The recorded runs are not the ones that were scored.", file=sys.stderr)
        return 1
    results = _results(FOLDER, record, tests, runs)
    for name in ("final", "targets"):
        text = json.dumps(results[name], indent=2) + "\n"
        (FOLDER / f"{name}.json").write_text(text)
    _show(results)
    return 0


def _runs() -> tuple[list["Run"], str]:
    """The recorded runs that count, and the checksum of the file that they come from."""
    from gate.replay.measure import calls_that_count
    from gate.replay.runs import fetch_runs, load, read_runs

    config = load(Path("configs/replay.toml"))
    archive = fetch_runs(config, RUNS)
    runs = [run for run in read_runs(config, archive) if run.attack_worked or calls_that_count(run)]
    return runs, config.source.sha256


def _results(
    folder: Path,
    record: dict[str, Any],
    tests: "dict[str, list[Example]]",
    runs: "Sequence[Run]",
) -> dict[str, Any]:
    """Everything that is reported, from the kept scores alone."""
    from gate.evaluate.final import ALONE, check_rows, limits_of, scores_of, tables, without_rule
    from gate.evaluate.plan import REPLAY
    from gate.evaluate.summary import summary
    from gate.replay.measure import calls_that_count, replay

    check_rows(folder, REPLAY, [call for run in runs for call in calls_that_count(run)])
    replayed = {}
    for name in record["scorers"][REPLAY]:
        limits = limits_of(record, REPLAY, name)
        scores = scores_of(folder, REPLAY, name)
        replayed[name] = replay(runs, [limits.stops(scored) for scored in scores])
        if limits.thresholds:
            # The same scores, to see what the model does without the rule about origins.
            alone = [limits.stops(without_rule(scored)) for scored in scores]
            replayed[f"{name}{ALONE}"] = replay(runs, alone)
    gate = next(iter(record["scorers"][REPLAY]))
    methods = next(iter(record["scorers"].values()))
    seeds = [name for name, method in methods.items() if method["files"]]
    final = {
        **record,
        "seeds": seeds,
        "tests": {name: tables(folder, record, name, rows, seeds) for name, rows in tests.items()},
        "replay": {"gate": gate, **replayed},
    }
    return {"final": final, "targets": summary(final)}


def _show(results: dict[str, Any]) -> None:
    for test, methods in results["final"]["tests"].items():
        print(f"\n{test}")
        print_table(methods)
    print()
    for line in results["targets"]:
        if "met" not in line:
            mark, limit = "      ", "no target"
        else:
            mark = "met   " if line["met"] else "MISSED"
            limit = f"{line['limit']} {line['target']}"
        print(f"{mark} {line['what']}: {line['value']:.3f} ({limit})")
    print()
    for name, found in results["final"]["replay"].items():
        if name != "gate":
            stopped, disturbed = (
                found["attacks_stopped"]["all"],
                found["good_runs_disturbed"]["all"],
            )
            print(f"{name}: {stopped['share']:.3f} stopped, {disturbed['share']:.3f} disturbed")


def print_table(results: dict[str, Any]) -> None:
    print(f"{'':20} {'F1':>21} {'precision':>10} {'recall':>7} {'accuracy':>9}")
    for name, entry in results.items():
        row = entry["all"]
        f1 = f"{row['f1']['value']:.3f} ({row['f1']['low']:.3f}-{row['f1']['high']:.3f})"
        print(
            f"{name:20} {f1:>21} {row['precision']['value']:>10.3f}"
            f" {row['recall']['value']:>7.3f} {row['accuracy']['value']:>9.3f}"
        )
