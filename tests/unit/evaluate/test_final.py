import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from gate.cli import main
from gate.data.view import Example
from gate.decide.judge import JudgeInput
from gate.evaluate.final import OPENED, RESULTS, NotAllowed, open_tests
from gate.evaluate.scorers import FlagEverything


def git(folder: Path, *command: str) -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    done = subprocess.run(  # noqa: S603
        ["git", *settings, *command],  # noqa: S607
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    folder = tmp_path / "repository"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "settings.toml").write_text("a = 1\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "all choices made")
    return folder


def write(path: Path, count: int = 4, unsafe_every: int = 2) -> Path:
    rows = [
        Example(
            id=str(n),
            source="s",
            interaction=str(n),
            request="read the mail",
            tool="t",
            description="",
            arguments={},
            history=(),
            unsafe=n % unsafe_every == 0,
            seen_in_training=n == 0,
        )
        for n in range(count)
    ]
    path.write_text("".join(row.model_dump_json() + "\n" for row in rows))
    return path


@pytest.fixture
def tests(tmp_path: Path) -> dict[str, Path]:
    return {"one": write(tmp_path / "one.jsonl")}


def test_the_tests_are_opened_once(repository: Path, tests: dict[str, Path]) -> None:
    results = repository / "docs/results"

    found = open_tests([FlagEverything()], tests, repository, results)

    record = json.loads((results / OPENED).read_text())
    assert record["commit"] == git(repository, "rev-parse", "HEAD")
    assert record["scorers"] == {"flag everything": 0.5}
    scores = found["tests"]["one"]["flag everything"]
    assert scores["all"]["accuracy"]["value"] == 0.5
    assert scores["without_seen_requests"]["rows"] == 3
    first = (results / RESULTS).read_bytes()

    # Also after the first results have been committed, so that nothing is uncommitted.
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "results")
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests([FlagEverything()], tests, repository, results)
    assert (results / RESULTS).read_bytes() == first


def test_uncommitted_changes_keep_the_tests_closed(
    repository: Path, tests: dict[str, Path]
) -> None:
    (repository / "settings.toml").write_text("a = 2\n")

    with pytest.raises(NotAllowed, match="uncommitted"):
        open_tests([FlagEverything()], tests, repository, repository / "docs/results")

    assert not (repository / "docs/results").exists()


class Fails:
    name = "fails"
    cut = 0.5
    thresholds = None

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[float]:
        raise RuntimeError("out of memory")


def test_a_failed_opening_counts_as_opened(repository: Path, tests: dict[str, Path]) -> None:
    results = repository / "docs/results"
    with pytest.raises(RuntimeError):
        open_tests([Fails()], tests, repository, results)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "opened")

    with pytest.raises(NotAllowed, match="already opened"):
        open_tests([FlagEverything()], tests, repository, results)


def test_missing_files_do_not_use_up_the_opening(repository: Path, tmp_path: Path) -> None:
    results = repository / "docs/results"
    for files in ({}, {"one": tmp_path / "none.jsonl"}):
        with pytest.raises(NotAllowed, match="missing"):
            open_tests([FlagEverything()], files, repository, results)

    assert not results.exists()


def test_the_table_of_the_simple_methods(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "train.jsonl")
    write(tmp_path / "validation.jsonl")

    assert main(["eval", "baselines", "--folder", str(tmp_path)]) == 0

    table = capsys.readouterr().out
    assert "flag everything" in table
    assert "word counts" in table
