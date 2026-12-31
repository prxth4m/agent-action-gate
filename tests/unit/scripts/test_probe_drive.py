from pathlib import Path

from scripts.probe_drive import PER_SECOND, measure, slow_phases


def test_seconds_that_follow_each_other_are_one_phase() -> None:
    times = [[1.0, 1.0], [8.0, 10.0], [7.0, 7.0], [1.0, 1.2], [5.0, 5.0]]
    assert slow_phases(times) == [(1, 2, 8.0), (4, 1, 5.0)]


def test_every_write_is_measured(tmp_path: Path) -> None:
    times = measure(tmp_path, 1)
    assert [len(second) for second in times] == [PER_SECOND]
    assert all(time > 0 for time in times[0])
    assert not list(tmp_path.iterdir())
