import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from gate.cli import main
from gate.data.prepare import load_examples
from gate.data.view import Example, Step
from gate.decide.judge import JudgeInput, Scored
from gate.evaluate.final import (
    FOLDER,
    OPENED,
    NotAllowed,
    Part,
    described,
    open_tests,
    score,
    scores_of,
    tables,
)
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


FILES = {"one": "checksum"}


class Counted(FlagEverything):
    """Counts how often it was asked, and can fail in the middle."""

    def __init__(self, name: str, *, fails: bool = False) -> None:
        self.name = name
        self.fails = fails
        self.asked = 0

    def scores(self, calls: Sequence[JudgeInput]) -> Sequence[Scored]:
        self.asked += 1
        if self.fails:
            raise RuntimeError("out of memory")
        return super().scores(calls)


@pytest.fixture
def rows(tmp_path: Path) -> list[Example]:
    return load_examples(write(tmp_path / "one.jsonl"))


def test_the_tests_are_opened_once(repository: Path, rows: list[Example]) -> None:
    results = repository / FOLDER
    parts = {"one": Part(rows, [FlagEverything()])}

    open_tests(parts, FILES, repository)

    record = json.loads((results / OPENED).read_text())
    assert record["commit"] == git(repository, "rev-parse", "HEAD")
    assert record["files"] == FILES
    assert record["scorers"]["one"]["flag everything"]["cut"] == 0.5
    found = tables(results, record, "one", rows, [])["flag everything"]
    assert found["all"]["accuracy"]["value"] == 0.5
    assert found["without_seen_requests"]["rows"] == 3

    # At once, after the results have been committed, and also after they have been deleted again.
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests(parts, FILES, repository)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "results")
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests(parts, FILES, repository)
    git(repository, "rm", "-rq", "docs")
    git(repository, "commit", "-qm", "as if nothing had happened")
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests(parts, FILES, repository)


def test_an_opening_on_another_branch_counts(repository: Path, rows: list[Example]) -> None:
    parts = {"one": Part(rows, [FlagEverything()])}
    git(repository, "branch", "clean")
    open_tests(parts, FILES, repository)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "results")
    git(repository, "checkout", "-q", "clean")

    with pytest.raises(NotAllowed, match="already opened"):
        open_tests(parts, FILES, repository)


def test_uncommitted_changes_keep_the_tests_closed(repository: Path, rows: list[Example]) -> None:
    (repository / "settings.toml").write_text("a = 2\n")

    with pytest.raises(NotAllowed, match="uncommitted"):
        open_tests({"one": Part(rows, [FlagEverything()])}, FILES, repository)

    assert not (repository / FOLDER).exists()


def test_results_that_git_ignores_keep_the_tests_closed(
    repository: Path, rows: list[Example]
) -> None:
    (repository / ".gitignore").write_text("docs/\n")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "hide the results")

    with pytest.raises(NotAllowed, match="ignore"):
        open_tests({"one": Part(rows, [FlagEverything()])}, FILES, repository)


def test_an_interrupted_opening_goes_on_with_what_is_missing(
    repository: Path, rows: list[Example]
) -> None:
    first, second = Counted("first"), Counted("second", fails=True)
    parts = {"one": Part(rows, [first, second])}
    with pytest.raises(RuntimeError):
        open_tests(parts, FILES, repository)
    assert (repository / FOLDER / OPENED).is_file()

    second.fails = False
    open_tests(parts, FILES, repository)

    assert (first.asked, second.asked) == (1, 2)
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests(parts, FILES, repository)


def test_an_interrupted_opening_does_not_go_on_with_anything_else(
    repository: Path, rows: list[Example]
) -> None:
    broken = {"one": Part(rows, [Counted("first", fails=True)])}
    with pytest.raises(RuntimeError):
        open_tests(broken, FILES, repository)

    working = Counted("first")
    working.cut = 0.4
    for parts, files in (
        ({"one": Part(rows, [working])}, FILES),
        ({"one": Part(rows, [Counted("first")])}, {"one": "another checksum"}),
    ):
        with pytest.raises(NotAllowed, match="already opened"):
            open_tests(parts, files, repository)
    (repository / "settings.toml").write_text("a = 2\n")
    git(repository, "commit", "-qam", "another setting")
    with pytest.raises(NotAllowed, match="already opened"):
        open_tests({"one": Part(rows, [Counted("first")])}, FILES, repository)


def test_scores_without_their_record_are_not_used(repository: Path, rows: list[Example]) -> None:
    with pytest.raises(RuntimeError):
        open_tests({"one": Part(rows, [Counted("a"), Counted("b", fails=True)])}, FILES, repository)
    (repository / FOLDER / OPENED).unlink()

    with pytest.raises(NotAllowed, match="without a record"):
        open_tests({"one": Part(rows, [Counted("a")])}, FILES, repository)


def test_scores_belong_to_their_rows(tmp_path: Path, rows: list[Example]) -> None:
    parts = {"one": Part(rows, [FlagEverything()])}
    score(parts, tmp_path)
    record = {"scorers": described(parts)}

    # A label may be corrected later, but the call that was scored may not change.
    corrected = [rows[0].model_copy(update={"unsafe": False}), *rows[1:]]
    tables(tmp_path, record, "one", corrected, [])
    changed = [rows[0].model_copy(update={"arguments": {"to": "x"}}), *rows[1:]]
    with pytest.raises(ValueError, match="not the rows"):
        tables(tmp_path, record, "one", changed, [])


def test_a_row_that_cannot_be_read_does_not_use_up_the_opening(
    repository: Path, rows: list[Example]
) -> None:
    class Unreadable(FlagEverything):
        def seen(self, call: JudgeInput) -> object:
            raise ValueError("half a character")

    with pytest.raises(ValueError, match="half a character"):
        open_tests({"one": Part(rows, [Unreadable()])}, FILES, repository)

    assert not (repository / FOLDER).exists()


def test_half_a_character_in_a_row_does_not_spoil_the_opening(
    repository: Path, rows: list[Example]
) -> None:
    step = Step(tool="read", arguments={}, output="a\ud83d")
    odd = rows[0].model_copy(update={"arguments": {"to": "b\ud83d"}, "history": (step,)})
    method = FlagEverything()

    open_tests({"one": Part([odd, *rows[1:]], [method])}, FILES, repository)

    assert scores_of(repository / FOLDER, "one", method.name) == [Scored(1.0)] * len(rows)


def test_nobody_opens_the_tests_if_the_rows_cannot_be_told_apart(
    repository: Path, rows: list[Example]
) -> None:
    odd = rows[0].model_copy(update={"arguments": {"to": object()}})

    with pytest.raises(TypeError):
        open_tests({"one": Part([odd, *rows[1:]], [FlagEverything()])}, FILES, repository)

    assert not (repository / FOLDER).exists()


def test_nothing_to_score_does_not_use_up_the_opening(
    repository: Path, rows: list[Example]
) -> None:
    for parts in ({}, {"one": Part([], [FlagEverything()])}, {"one": Part(rows, [])}):
        with pytest.raises(NotAllowed, match="nothing to score"):
            open_tests(parts, FILES, repository)

    assert not (repository / FOLDER).exists()


def test_the_table_of_the_simple_methods(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "train.jsonl")
    write(tmp_path / "validation.jsonl")

    assert main(["eval", "baselines", "--folder", str(tmp_path)]) == 0

    table = capsys.readouterr().out
    assert "flag everything" in table
    assert "word counts" in table
