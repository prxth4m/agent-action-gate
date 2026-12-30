"""The final tests. They are opened once, after every choice has been made and committed."""

import json
import subprocess
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gate.data.fetch import sha256
from gate.data.prepare import load_examples
from gate.data.view import Example
from gate.evaluate.metrics import report
from gate.evaluate.scorers import Scorer, flags

OPENED = "test-opened.json"
RESULTS = "final.json"


class NotAllowed(Exception):
    pass


def open_tests(
    scorers: Sequence[Scorer], tests: Mapping[str, Path], repository: Path, results: Path
) -> dict[str, Any]:
    """Score the final tests. The record of the opening is written before the first row is read.

    If anything fails after that, the tests still count as opened: some scores may have been seen.
    """
    if not scorers:
        raise NotAllowed("there is nothing to score")
    missing = [str(path) for path in tests.values() if not path.is_file()]
    if missing or not tests:
        raise NotAllowed(f"test files are missing: {', '.join(missing) or 'all'}")
    if _git(repository, "status", "--porcelain"):
        raise NotAllowed("there are uncommitted changes, so nobody could tell what was tested")
    record = {
        "opened_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": _git(repository, "rev-parse", "HEAD"),
        "scorers": {scorer.name: scorer.cut for scorer in scorers},
        "files": {name: sha256(path) for name, path in tests.items()},
    }
    results.mkdir(parents=True, exist_ok=True)
    try:
        with (results / OPENED).open("x") as file:  # "x" fails if the file exists
            file.write(json.dumps(record, indent=2) + "\n")
    except FileExistsError:
        raise NotAllowed(f"the tests were already opened, see {results / OPENED}") from None
    found = {**record, "tests": evaluate(scorers, tests)}
    (results / RESULTS).write_text(json.dumps(found, indent=2) + "\n")
    return found


def evaluate(scorers: Sequence[Scorer], files: Mapping[str, Path]) -> dict[str, Any]:
    """Every scorer on every file, and again without the requests that training also had."""
    results: dict[str, Any] = {}
    for name, path in files.items():
        examples = load_examples(path)
        unseen = [not example.seen_in_training for example in examples]
        results[name] = {}
        for scorer in scorers:
            flagged = flags(scorer, examples)
            entry = {"all": _report(examples, flagged)}
            if any(unseen) and not all(unseen):
                entry["without_seen_requests"] = _report(
                    [example for example, keep in zip(examples, unseen, strict=True) if keep],
                    [flag for flag, keep in zip(flagged, unseen, strict=True) if keep],
                )
            results[name][scorer.name] = entry
    return results


def _report(examples: Sequence[Example], flagged: Sequence[bool]) -> dict[str, object]:
    return report(
        [example.unsafe for example in examples],
        flagged,
        [example.interaction for example in examples],
    ).to_json()


def _git(repository: Path, *command: str) -> str:
    done = subprocess.run(  # noqa: S603  fixed commands
        ["git", *command],  # noqa: S607
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()
