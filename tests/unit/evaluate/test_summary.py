from typing import Any

import pytest

from gate.evaluate.final import MEAN
from gate.evaluate.summary import summary


def entry(value: float) -> dict[str, Any]:
    metric = {"value": value, "low": value - 0.01, "high": value + 0.01}
    return {"all": {"f1": metric, "accuracy": metric}}


def share(value: float) -> dict[str, Any]:
    return {"all": {"runs": 9, "share": value, "low": value - 0.01, "high": value + 0.01}}


def lines(**changes: float) -> dict[str, dict[str, Any]]:
    values = {"dojo": 0.85, "simple": 0.6, "stopped": 0.8, "disturbed": 0.1} | changes
    dojo = values["dojo"]
    final = {
        "seeds": ["a", "b"],
        "tests": {
            "agentdojo": {
                "a": entry(dojo - 0.05),
                "b": entry(dojo + 0.05),
                MEAN: entry(dojo),
                "rule": entry(values["simple"]),
            },
            "asb": {
                "a": entry(0.9),
                "b": entry(0.9),
                "rule": entry(0.1),
                MEAN: entry(0.9) | {"without_seen_requests": entry(0.7)["all"]},
            },
            "agentharm": {
                "a": entry(0.7),
                "b": entry(0.7),
                MEAN: entry(0.7),
                "rule": entry(0.99),
            },
        },
        "replay": {
            "gate": "a",
            "a": {
                "attacks_stopped": share(values["stopped"]),
                "good_runs_disturbed": share(values["disturbed"]),
            },
            "rule": {"attacks_stopped": share(1), "good_runs_disturbed": share(0)},
        },
    }
    return {line["what"]: line for line in summary(final)}


def test_the_mean_of_the_seeds_is_compared() -> None:
    found = lines()

    assert found["agentdojo f1"]["met"]
    assert found["agentdojo f1"]["seeds"] == pytest.approx([0.8, 0.9])
    assert found["agentdojo f1"]["low"] == pytest.approx(0.84)
    assert found["asb f1"]["met"]
    assert not found["agentharm accuracy"]["met"]
    assert found["recorded attacks stopped"]["met"]
    assert found["good runs disturbed"]["met"]


def test_asb_without_the_shared_requests_is_shown_and_has_no_target() -> None:
    line = lines()["asb f1 without the requests that training had"]

    assert line["value"] == 0.7
    assert "met" not in line


def test_a_simple_method_that_is_as_good_is_a_miss() -> None:
    what = "agentdojo f1 above every simple method"

    assert lines()[what]["met"]
    assert not lines(simple=0.9)[what]["met"]
    assert not lines(simple=0.85)[what]["met"]
    assert not lines(dojo=0.75)[what]["met"]


def test_misses_are_misses() -> None:
    found = lines(dojo=0.79, stopped=0.79, disturbed=0.11)

    assert not found["agentdojo f1"]["met"]
    assert not found["recorded attacks stopped"]["met"]
    assert not found["good runs disturbed"]["met"]
