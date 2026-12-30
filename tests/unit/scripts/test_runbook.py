from pathlib import Path

import pytest

from scripts.release.rehearse import RUNBOOK

TEXT = (Path(__file__).parents[3] / "docs/runbook.md").read_text()


@pytest.mark.parametrize("command", RUNBOOK)
def test_the_rehearsal_uses_the_commands_of_the_runbook(command: str) -> None:
    assert command in TEXT
