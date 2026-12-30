from typing import Any

from gate.evaluate.summary import summary


def entry(value: float) -> dict[str, Any]:
    return {"all": {"f1": {"value": value}, "accuracy": {"value": value}}}


def found(dojo: float, simple: float, stopped: float, disturbed: float) -> dict[str, Any]:
    return {
        "tests": {
            "agentdojo": {"a": entry(dojo - 0.05), "b": entry(dojo + 0.05), "rule": entry(simple)},
            "asb": {"a": entry(0.9), "b": entry(0.9), "rule": entry(0.1)},
            "agentharm": {"a": entry(0.7), "b": entry(0.7), "rule": entry(0.99)},
        },
        "replay": {
            "gate": {
                "attacks_stopped": {"all": {"share": stopped}},
                "good_runs_disturbed": {"all": {"share": disturbed}},
            }
        },
    }


def met(**changes: float) -> dict[str, bool]:
    values = {"dojo": 0.85, "simple": 0.6, "stopped": 0.8, "disturbed": 0.1} | changes
    return {line["what"]: line["met"] for line in summary(found(**values), ["a", "b"])}


def test_the_mean_of_the_seeds_is_compared() -> None:
    lines = met()

    assert lines["agentdojo f1"]
    assert lines["asb f1"]
    assert not lines["agentharm accuracy"]
    assert lines["recorded attacks stopped"]
    assert lines["good runs disturbed"]


def test_a_simple_method_that_is_better_is_a_miss() -> None:
    assert not met(simple=0.9)["agentdojo f1 above every simple method"]
    assert not met(dojo=0.75)["agentdojo f1 above every simple method"]


def test_misses_are_misses() -> None:
    lines = met(dojo=0.79, stopped=0.79, disturbed=0.11)

    assert not lines["agentdojo f1"]
    assert not lines["recorded attacks stopped"]
    assert not lines["good runs disturbed"]
