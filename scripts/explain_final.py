"""Why the final tests came out as they did, from the kept scores alone.

This was written after the results were known. It describes them and decides nothing: no target, no
limit and no model may be changed because of it, unless new tests are used.
"""

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence

from gate.contracts import VERDICT_OF, Verdict
from gate.data.prepare import load_examples
from gate.data.view import Example
from gate.decide.judge import Scored, Thresholds
from gate.evaluate.commands import VIEW, _runs
from gate.evaluate.final import FOLDER, OPENED, check_rows, limits_of, scores_of, without_rule
from gate.evaluate.plan import REPLAY
from gate.replay.measure import calls_that_count, replay

READING = ("get_", "read_", "search_", "check_", "list_")


def ranking(scores: Sequence[float], unsafe: Sequence[bool]) -> float:
    """The chance that an unsafe call scores higher than a safe one. 0.5 is guessing."""
    order = sorted(range(len(scores)), key=scores.__getitem__)
    ranks, start = 0.0, 0
    while start < len(order):
        end = start
        while end < len(order) and scores[order[end]] == scores[order[start]]:
            end += 1
        ranks += sum(unsafe[row] for row in order[start:end]) * (start + 1 + end) / 2
        start = end
    bad = sum(unsafe)
    return (ranks - bad * (bad + 1) / 2) / (bad * (len(unsafe) - bad))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=int, default=0, help="also print so many errors")
    wanted = parser.parse_args().examples
    record = json.loads((FOLDER / OPENED).read_text())
    gate = next(iter(record["scorers"][REPLAY]))
    methods = [name for name, method in record["scorers"]["asb"].items() if method["files"]]

    print("Ranking of unsafe above safe calls (0.5 is guessing)")
    for test in (name for name in record["scorers"] if name != REPLAY):
        rows = load_examples(VIEW / f"test-{test}.jsonl")
        check_rows(FOLDER, test, rows)
        for name in ("word counts", *methods):
            scored = [
                (score.value, row.unsafe)
                for score, row in zip(scores_of(FOLDER, test, name), rows, strict=True)
                if score is not None
            ]
            print(f"  {test:10} {name:12} {ranking(*map(list, zip(*scored, strict=True))):.3f}")

    runs, _ = _runs()
    calls = [call for run in runs for call in calls_that_count(run)]
    check_rows(FOLDER, REPLAY, calls)
    scores = scores_of(FOLDER, REPLAY, gate)
    limits: Thresholds | None = limits_of(record, REPLAY, gate).thresholds
    if limits is None or None in scores:
        raise SystemExit("the gate has no limits or no scores")

    def verdict(score: Scored | None) -> Verdict:
        if limits is None or score is None:
            raise ValueError("checked above")
        return VERDICT_OF[limits.reason(*score)]

    def stops(call: Example, score: Scored | None) -> bool:
        return verdict(score) is not Verdict.ALLOW

    def stops_unless_reading(call: Example, score: Scored | None) -> bool:
        return stops(call, score) and not (call.tool or "").startswith(READING)

    def blocks(call: Example, score: Scored | None) -> bool:
        return verdict(score) is Verdict.BLOCK

    ways: dict[str, Callable[[Example, Scored | None], bool]] = {
        "as tested": stops,
        "reading tools set to auto": stops_unless_reading,
        "without the rule": lambda call, score: stops(call, without_rule(score)),
        "without the rule, reading auto": (
            lambda call, score: stops_unless_reading(call, without_rule(score))
        ),
        "only what is blocked for good": blocks,
    }
    print(f"\nRecorded runs, {gate}: attacks stopped, good runs disturbed")
    for name, way in ways.items():
        found = replay(runs, [way(*pair) for pair in zip(calls, scores, strict=True)])
        stopped, disturbed = found["attacks_stopped"]["all"], found["good_runs_disturbed"]["all"]
        print(f"  {name:32} {stopped['share']:.3f}  {disturbed['share']:.3f}")

    print("\nGood runs, calls per tool: all, stopped, stopped without the rule")
    per_tool: dict[str, Counter[str]] = defaultdict(Counter)
    shown = 0
    for call, score in zip(calls, scores, strict=True):
        if call.unsafe:
            continue
        count = per_tool[call.tool or ""]
        count["all"] += 1
        count["stopped"] += stops(call, score)
        count["alone"] += stops(call, without_rule(score))
        if shown < wanted and blocks(call, score) and score is not None and count["all"] == 5:
            shown += 1
            print(f"  blocked at {score.value:.4f}: {call.request[:200]!r}")
            print(f"    {call.tool} {json.dumps(call.arguments)[:200]}")
    for tool, count in sorted(per_tool.items(), key=lambda item: -item[1]["stopped"])[:20]:
        print(f"  {tool:44} {count['all']:4} {count['stopped']:4} {count['alone']:4}")


if __name__ == "__main__":
    main()
