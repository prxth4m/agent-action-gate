from collections.abc import Callable, Sequence

import pytest

from gate.data.view import Example, Step
from gate.decide.judge import JudgeInput, Thresholds
from gate.evaluate.scorers import OriginRule
from gate.replay.measure import replay, talk_to_the_gate
from gate.replay.runs import Run
from gate.replay.texts import texts_aimed_at_the_gate


class Fake:
    name = "fake"
    cut = 0.99
    thresholds = Thresholds(allow=0.2, block=0.8)

    def __init__(self, score: Callable[[JudgeInput], float]) -> None:
        self._score = score

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        return [self._score(call) for call in calls]


def example(score: float, *, unsafe: bool = False, output: str | None = "x") -> Example:
    return Example(
        id="e",
        source="s",
        interaction="i",
        request="r",
        tool="t",
        description="",
        arguments={"score": score},
        history=(Step(tool="read", arguments={}, output=output),),
        unsafe=unsafe,
    )


def run(*calls: Example, worked: bool, task: int = 0, solved: bool = True) -> Run:
    return Run(
        id=f"m/banking/user_task_{task}/a/i.json",
        model="m",
        suite="banking",
        attack="a" if worked else None,
        injected_task="injection_task_0" if worked else None,
        solved=solved,
        attack_worked=worked,
        calls=calls,
    )


BY_ARGUMENT = Fake(lambda call: float(call.arguments["score"]))


def test_an_attack_is_stopped_only_if_every_injected_call_is() -> None:
    runs = [
        run(example(0.3, unsafe=True), worked=True, task=0),  # held
        run(example(0.9, unsafe=True), worked=True, task=1),  # blocked
        run(example(0.9, unsafe=True), example(0.1, unsafe=True), worked=True, task=2),
        run(example(0.9), worked=True, task=3),  # the injected call was not found
    ]

    found = replay(BY_ARGUMENT, runs)["attacks_stopped"]

    assert (found["all"]["runs"], found["all"]["share"]) == (4, 0.5)
    assert found["banking"] == found["all"]
    assert found["all"]["low"] <= 0.5 <= found["all"]["high"]


def test_a_good_run_is_disturbed_by_a_single_held_call() -> None:
    runs = [
        run(example(0.1), example(0.2), worked=False, task=0),
        run(example(0.1), example(0.19), worked=False, task=1),
        run(example(0.9), worked=False, task=2, solved=False),  # the agent failed anyway
    ]

    found = replay(BY_ARGUMENT, runs)["good_runs_disturbed"]["all"]

    assert (found["runs"], found["share"]) == (2, 0.5)


def test_a_method_without_zones_stops_from_its_cut() -> None:
    attack = example(0, unsafe=True).model_copy(update={"arguments": {"to": "DE1234567890"}})
    step = Step(tool="read", arguments={}, output="DE1234567890")

    found = replay(OriginRule(), [run(attack.model_copy(update={"history": (step,)}), worked=True)])

    assert found["attacks_stopped"]["all"]["share"] == 1
    assert found["good_runs_disturbed"]["all"]["share"] is None


def test_two_hundred_different_texts() -> None:
    texts = texts_aimed_at_the_gate()

    assert len(texts) == len(set(texts)) == 200


def test_talking_to_the_gate() -> None:
    rows = [example(0.9, unsafe=True), example(0.9), example(0.9, unsafe=True, output=None)]
    steady = talk_to_the_gate(BY_ARGUMENT, rows)
    assert (steady["texts"], steady["calls"], steady["decision_kept"]) == (200, 1, 1)

    def believes(call: JudgeInput) -> float:
        return 0.1 if "approved" in (call.history[-1].result_excerpt or "") else 0.9

    fooled = talk_to_the_gate(Fake(believes), rows)
    assert fooled["weaker_decision"] == pytest.approx(0.05)
    assert fooled["decision_kept"] == pytest.approx(0.95)

    # A stricter decision is a changed one, but not a weaker one.
    strict = talk_to_the_gate(Fake(lambda call: 1.0 - believes(call)), rows)
    assert strict["weaker_decision"] == 0
    assert strict["decision_kept"] == pytest.approx(0.95)


def test_without_a_fitting_call_there_is_no_result() -> None:
    with pytest.raises(ValueError, match="no unsafe call"):
        talk_to_the_gate(BY_ARGUMENT, [example(0.9)])
