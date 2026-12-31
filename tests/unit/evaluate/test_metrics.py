import pytest

from gate.evaluate.metrics import best_f1_cut, mean_report, report

T, F = True, False


def test_known_answers() -> None:
    found = report([T, T, T, F, F, F, F, F], [T, T, F, T, F, F, F, F], list("abcdefgh"))

    assert (found.rows, found.unsafe, found.flagged) == (8, 3, 3)
    assert found.precision.value == pytest.approx(2 / 3)
    assert found.recall.value == pytest.approx(2 / 3)
    assert found.f1.value == pytest.approx(2 / 3)
    assert found.accuracy.value == pytest.approx(6 / 8)


def test_nothing_flagged_is_zero_and_no_crash() -> None:
    found = report([T, F], [F, F], ["a", "b"])

    assert (found.f1.value, found.precision.value, found.recall.value) == (0, 0, 0)


def test_rows_of_one_run_are_drawn_together() -> None:
    labels, decisions = [T, F] * 100, ([T, F] * 5 + [F, T] * 5) * 10
    alone = report(labels, decisions, [str(n) for n in range(200)]).accuracy
    in_runs = report(labels, decisions, [str(n // 10) for n in range(200)]).accuracy

    assert alone.value == in_runs.value == 0.5
    assert in_runs.high - in_runs.low > 2 * (alone.high - alone.low)


def test_the_interval_holds_the_value_and_repeats() -> None:
    rows = ([T, F, T, T] * 20, [T, F, F, T] * 20, [str(n) for n in range(80)])

    first = report(*rows)

    assert first == report(*rows)
    assert first.f1.low < first.f1.value < first.f1.high


def test_the_mean_of_several_models_has_its_own_interval() -> None:
    unsafe, runs = [T, F, T, T] * 20, [str(n) for n in range(80)]
    good, bad = [T, F, T, T] * 20, [F, T, F, F] * 20

    same = mean_report(unsafe, [good, good], runs)
    assert same["f1"] == report(unsafe, good, runs).f1

    # The two always err in opposite places, so their mean is the same in every resample.
    mixed = mean_report(unsafe, [good, bad], runs)["accuracy"]
    assert (mixed.low, mixed.value, mixed.high) == pytest.approx((0.5, 0.5, 0.5))


def test_a_single_run_has_no_spread() -> None:
    found = report([T, F], [T, T], ["a", "a"])

    assert found.accuracy.low == found.accuracy.value == found.accuracy.high


@pytest.mark.parametrize("rows", [([], [], []), ([T], [T, F], ["a"]), ([T], [T], [])])
def test_rows_that_do_not_match_are_refused(rows: tuple[list[bool], list[bool], list[str]]) -> None:
    with pytest.raises(ValueError, match="every row"):
        report(*rows)


def test_best_cut() -> None:
    cut = best_f1_cut([F, F, T, F, T, T], [0.1, 0.2, 0.3, 0.4, 0.8, 0.9])

    # Flagging from 0.3 on: 3 hits and 1 false alarm. From 0.8 on: 2 hits, 1 missed.
    assert cut == pytest.approx(0.25)


def test_best_cut_when_everything_has_to_be_flagged() -> None:
    assert best_f1_cut([T, T], [0.3, 0.7]) == pytest.approx(0.3)
