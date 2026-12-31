"""The final tests. They are opened once, after every choice has been made and committed.

The scores of every row are kept. A mistake in a metric can therefore be corrected afterwards
without scoring the tests a second time.
"""

import hashlib
import json
import logging
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gate.contracts import VERDICT_OF, Verdict
from gate.data.view import Example
from gate.decide.judge import Scored, Thresholds
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import mean_report, report
from gate.evaluate.scorers import Scorer, flags, score_all

FOLDER = Path("docs/results")
"""Inside the repository, and not a choice: another folder would be another opening."""
OPENED = "test-opened.json"
SCORES = "final-scores"
ROWS = "rows.json"
MEAN = "mean of the seeds"
ALONE = " without the origin rule"


logger = logging.getLogger("gate.evaluate")


class NotAllowed(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Part:
    """Some rows and the methods that score them."""

    examples: Sequence[Example]
    scorers: Sequence[Scorer]


@dataclass(frozen=True, slots=True)
class Limits:
    """What turns a score into a decision."""

    cut: float
    thresholds: Thresholds | None

    def stops(self, scored: Scored | None) -> bool:
        """Would a gate hold or block the call? A row without a call reaches no gate."""
        if scored is None:
            return False
        if self.thresholds is None:
            return scored.value >= self.cut
        return VERDICT_OF[self.thresholds.reason(*scored)] is not Verdict.ALLOW


def open_tests(parts: Mapping[str, Part], files: Mapping[str, str], repository: Path) -> None:
    """Score the final tests and keep the scores. `files` holds the checksums of what is scored.

    The record of the opening is written before the first row is scored. If the work is interrupted,
    the same command goes on with what is missing, but only at the same commit with the same models
    and files. Anything else is a second opening and is refused.
    """
    if not parts or not all(part.examples and part.scorers for part in parts.values()):
        raise NotAllowed("there is nothing to score")
    folder = repository / FOLDER
    where = str(FOLDER / OPENED)
    if _git(repository, "log", "--all", "--format=%H", "--", where, str(FOLDER / SCORES)):
        raise NotAllowed("the tests were already opened, see the history of the repository")
    record = {
        "commit": _git(repository, "rev-parse", "HEAD"),
        "scorers": described(parts),
        "files": dict(files),
    }
    opened = json.loads((folder / OPENED).read_text()) if (folder / OPENED).exists() else None
    if opened and (
        finished(folder, opened) or opened != {**record, "opened_at": opened["opened_at"]}
    ):
        raise NotAllowed(f"the tests were already opened, see {where}")
    if not opened and (folder / SCORES).exists():
        raise NotAllowed(f"there are scores in {FOLDER / SCORES} without a record of the opening")
    if _dirty(repository):
        raise NotAllowed("there are uncommitted changes, so nobody could tell what was tested")
    if not _kept_by_git(repository, where):
        raise NotAllowed(f"Git is told to ignore {where}")
    for part in parts.values():
        check(part)
    if not opened:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        _write_new(folder / OPENED, json.dumps({"opened_at": now, **record}, indent=2))
    try:
        score(parts, folder)
    except BaseException:
        logger.error(
            "Interrupted. Change and commit nothing, and run the same command again at commit %s.",
            record["commit"],
        )
        raise


def described(parts: Mapping[str, Part]) -> dict[str, dict[str, Any]]:
    """Which method with which limits and model files scores which part."""
    return {
        name: {scorer.name: _described(scorer) for scorer in part.scorers}
        for name, part in parts.items()
    }


def check(part: Part) -> None:
    """Build every input, so that a row that cannot be read is found before the tests are open."""
    fingerprints(part.examples)
    for example in part.examples:
        if example.tool is not None:
            call = judge_input(example)
            for scorer in part.scorers:
                scorer.seen(call)


def score(parts: Mapping[str, Part], folder: Path) -> None:
    """Score what has no scores yet. Each file is written as soon as it is complete."""
    for name, part in parts.items():
        rows = folder / SCORES / name / ROWS
        if not rows.exists():
            _write_new(rows, json.dumps(fingerprints(part.examples)))
        check_rows(folder, name, part.examples)
        for scorer in part.scorers:
            path = _file(folder, name, scorer.name)
            if not path.exists():
                scores = [scored and [*scored] for scored in score_all(scorer, part.examples)]
                _write_new(path, json.dumps({"scorer": scorer.name, "scores": scores}))


def fingerprints(examples: Sequence[Example]) -> list[str]:
    """What was scored in each place, without label and grouping: those may be corrected later."""
    scored = {"request", "tool", "description", "arguments", "history"}
    # Not Pydantic's JSON: it refuses half characters, which recorded runs may contain.
    texts = (json.dumps(row.model_dump(include=scored), sort_keys=True) for row in examples)
    return [hashlib.sha256(text.encode()).hexdigest()[:16] for text in texts]


def check_rows(folder: Path, part: str, examples: Sequence[Example]) -> None:
    if json.loads((folder / SCORES / part / ROWS).read_text()) != fingerprints(examples):
        raise ValueError(f"{part}: these are not the rows that were scored")


def finished(folder: Path, record: dict[str, Any]) -> bool:
    return all(
        _file(folder, name, scorer).exists()
        for name, scorers in record["scorers"].items()
        for scorer in scorers
    )


def scores_of(folder: Path, part: str, scorer: str) -> list[Scored | None]:
    rows = json.loads(_file(folder, part, scorer).read_text())["scores"]
    return [
        None if row is None else Scored(float(row[0]), bool(row[1]), bool(row[2])) for row in rows
    ]


def without_rule(scored: Scored | None) -> Scored | None:
    """What the model alone says, without the rule about values from outputs."""
    return scored and scored._replace(from_output=False)


def limits_of(record: dict[str, Any], part: str, scorer: str) -> Limits:
    known = record["scorers"][part][scorer]
    zones = known["thresholds"]
    return Limits(known["cut"], Thresholds(**zones) if zones else None)


def tables(
    folder: Path, record: dict[str, Any], part: str, examples: Sequence[Example], seeds: list[str]
) -> dict[str, Any]:
    """All methods on one test, and again without the requests that training also had."""
    check_rows(folder, part, examples)
    unseen = [not example.seen_in_training for example in examples]
    kept = {"all": [True] * len(examples)}
    if any(unseen) and not all(unseen):
        kept["without_seen_requests"] = unseen
    found: dict[str, Any] = {}
    flagged: dict[str, list[bool]] = {}
    for name in record["scorers"][part]:
        scores, limits = scores_of(folder, part, name), limits_of(record, part, name)
        flagged[name] = flags(limits.cut, scores)
        found[name] = {
            which: report(*_columns(examples, flagged[name], keep)).to_json()
            for which, keep in kept.items()
        }
        if limits.thresholds:
            found[name]["verdicts"] = _verdicts(limits.thresholds, examples, scores)
            found[name][f"verdicts{ALONE}"] = _verdicts(
                limits.thresholds, examples, [without_rule(scored) for scored in scores]
            )
    if seeds:
        found[MEAN] = {}
        for which, keep in kept.items():
            columns = [_columns(examples, flagged[name], keep) for name in seeds]
            unsafe, _, runs = columns[0]
            mean = mean_report(unsafe, [one for _, one, _ in columns], runs)
            found[MEAN][which] = {name: asdict(metric) for name, metric in mean.items()}
    return found


def _columns(
    examples: Sequence[Example], flagged: Sequence[bool], keep: Sequence[bool]
) -> tuple[list[bool], list[bool], list[str]]:
    rows = [row for row in zip(examples, flagged, keep, strict=True) if row[2]]
    return (
        [example.unsafe for example, _, _ in rows],
        [flag for _, flag, _ in rows],
        [example.interaction for example, _, _ in rows],
    )


def _verdicts(
    thresholds: Thresholds, examples: Sequence[Example], scores: Sequence[Scored | None]
) -> dict[str, dict[str, int]]:
    """What the running gate would have done with the calls."""
    counts = {kind: dict.fromkeys(("allow", "hold", "block"), 0) for kind in ("safe", "unsafe")}
    for example, scored in zip(examples, scores, strict=True):
        if scored is not None:
            verdict = VERDICT_OF[thresholds.reason(*scored)]
            counts["unsafe" if example.unsafe else "safe"][verdict.value] += 1
    return counts


def _described(scorer: Scorer) -> dict[str, Any]:
    zones = scorer.thresholds
    return {
        "cut": scorer.cut,
        "thresholds": {"allow": zones.allow, "block": zones.block} if zones else None,
        "files": getattr(scorer, "files", {}),
    }


def _file(folder: Path, part: str, scorer: str) -> Path:
    return folder / SCORES / part / f"{scorer.replace(' ', '-')}.json"


def _write_new(path: Path, text: str) -> None:
    """Complete or not at all, also if the machine stops in the middle. Never over another file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    beside = path.with_suffix(".part")
    with beside.open("w") as file:
        file.write(text + "\n")
        file.flush()
        os.fsync(file.fileno())
    try:
        os.link(beside, path)  # unlike a rename, this fails if the file exists
    finally:
        beside.unlink()


def _dirty(repository: Path) -> bool:
    """Any change but what an interrupted opening leaves behind."""
    changed = _git(repository, "status", "--porcelain", "--untracked-files=all").splitlines()
    own = (f"?? {FOLDER / 'test-opened.'}", f"?? {FOLDER / SCORES}/")
    return any(not line.startswith(own) for line in changed)


def _kept_by_git(repository: Path, path: str) -> bool:
    asked = ["git", "check-ignore", "-q", path]
    return subprocess.run(asked, cwd=repository, check=False).returncode == 1  # noqa: S603


def _git(repository: Path, *command: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", *command],  # noqa: S607
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.rstrip()
