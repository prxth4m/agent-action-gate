import os
import re
import subprocess
from pathlib import Path

import pytest

from scripts.release.rehearse import RUNBOOK

TEXT = (Path(__file__).parents[3] / "docs/runbook.md").read_text()


@pytest.mark.parametrize("command", RUNBOOK)
def test_the_rehearsal_uses_the_commands_of_the_runbook(command: str) -> None:
    assert command in TEXT


@pytest.mark.parametrize(("section", "copy"), [("Upgrade", "before"), ("Go back", "after")])
def test_a_block_that_runs_again_does_not_destroy_the_first_copy(
    section: str, copy: str, tmp_path: Path
) -> None:
    """After a failure in the middle, the database is no longer the one that the copy came from."""
    text = TEXT.split(f"## {section}\n")[1].split("\n## ")[0]
    block = re.findall(r"```sh\n(\( set.*?)```", text, re.DOTALL)[0]
    for program in ("docker", "git", "make"):
        file = tmp_path / "bin" / program
        file.parent.mkdir(exist_ok=True)
        # `make setup` fails, as it does without a network.
        file.write_text(
            f'#!/bin/sh\necho "{program} $*" >> "$SEEN"\necho dump\n[ {program} != make ]\n'
        )
        file.chmod(0o755)
    kept = tmp_path / ".local" / f"{copy}-2.dump"
    kept.parent.mkdir()
    (kept.parent / "before-2.dump").touch()
    if copy == "before":
        kept.unlink()
    seen = tmp_path / "seen"

    def run() -> list[str]:
        seen.write_text("")
        done = subprocess.run(  # noqa: S603
            ["bash", "-c", block.replace("<new version>", "2").replace("<old version>", "1")],  # noqa: S607
            cwd=tmp_path,
            env={**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "SEEN": str(seen)},
            check=False,
            capture_output=True,
        )
        assert done.returncode != 0
        return seen.read_text().splitlines()

    assert run()[-1] == "make setup"
    kept.write_text("the first copy")
    commands = run()
    assert kept.read_text() == "the first copy"
    assert not [line for line in commands if "--clean" in line or line.startswith(("git", "make"))]
