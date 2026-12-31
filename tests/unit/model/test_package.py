import os
from pathlib import Path

import pytest

from gate.model.package import processors


@pytest.mark.parametrize(
    ("limit", "expected"),
    [("100000 100000", 1), ("150000 100000", 2), ("50000 100000", 1), ("99900000 100000", None)],
)
def test_the_model_uses_no_more_threads_than_the_container_may(
    limit: str, expected: int | None, tmp_path: Path
) -> None:
    file = tmp_path / "cpu.max"
    file.write_text(limit + "\n")
    assert processors(file) == min(expected or 999, os.process_cpu_count() or 1)


def test_without_a_limit_all_processors_count(tmp_path: Path) -> None:
    file = tmp_path / "cpu.max"
    assert processors(file) == os.process_cpu_count()
    file.write_text("max 100000\n")
    assert processors(file) == os.process_cpu_count()
