import json
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from gate.data.config import DataConfig, SourceFile
from gate.data.fetch import HOST, fetch, sha256
from gate.data.split import group_of, key, split
from gate.data.view import Example, test_example, training_example

MANIFEST = "manifest.json"


def prepare(config: DataConfig, folder: Path, host: str = HOST) -> dict[str, Any]:
    """Write the gate view of all rows and return the manifest: counts and checksums, no content."""

    def read(file: SourceFile, convert: Callable[[dict[str, Any]], Example]) -> list[Example]:
        path = fetch(config.source, file, folder / "raw", host)
        # Not splitlines(): a request may contain a character that Python also takes for a line end.
        with path.open(encoding="utf-8", newline="\n") as lines:
            examples = [convert(json.loads(line)) for line in lines]
        if len(examples) != file.rows:
            raise ValueError(f"{file.path}: expected {file.rows} rows, got {len(examples)}")
        return examples

    supplied = [row for file in config.training.values() for row in read(file, training_example)]
    calls = [row for row in supplied if row.tool]
    distinct = _distinct(calls)
    training, validation = split(distinct, config.split.validation, config.split.seed)
    # Both parts count as seen: validation decides on thresholds and settings.
    seen = {key(row.request) for row in calls}

    target = folder / "gate-view"
    target.mkdir(parents=True, exist_ok=True)
    files = {
        "train": _write(target / "train.jsonl", training),
        "validation": _write(target / "validation.jsonl", validation),
    }
    for name, file in config.tests.items():
        rows = _marked(read(file, test_example), seen)
        files[f"test-{name}"] = _write(target / f"test-{name}.jsonl", rows)
    manifest = {
        "dataset": config.source.dataset,
        "revision": config.source.revision,
        "split": config.split.model_dump(),
        "dropped": {
            "without_call": len(supplied) - len(calls),
            "duplicates": len(calls) - len(distinct),
        },
        "files": files,
    }
    (target / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def load_examples(path: Path) -> list[Example]:
    with path.open(encoding="utf-8", newline="\n") as lines:
        return [Example.model_validate_json(line) for line in lines]


def _distinct(examples: Iterable[Example]) -> list[Example]:
    """Without the agent's thoughts, some rows are the same call with the same label."""
    first: dict[str, Example] = {}
    for row in examples:
        content = row.model_dump(exclude={"id", "source", "interaction"})
        first.setdefault(json.dumps(content, sort_keys=True), row)
    return list(first.values())


def _marked(rows: Sequence[Example], seen: set[str]) -> list[Example]:
    """Mark the rows whose request, or the request it starts with, was seen before."""
    groups = group_of(seen | {key(row.request) for row in rows})
    seen_groups = {groups[request] for request in seen}
    return [
        row.model_copy(update={"seen_in_training": groups[key(row.request)] in seen_groups})
        for row in rows
    ]


def _write(path: Path, examples: Iterable[Example]) -> dict[str, Any]:
    rows = list(examples)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row.model_dump(mode="json"), ensure_ascii=False) + "\n")
    return {
        "sha256": sha256(path),
        "rows": len(rows),
        "requests": len({key(row.request) for row in rows}),
        "unsafe": sum(row.unsafe for row in rows),
        "without_call": sum(row.tool is None for row in rows),
        "with_seen_request": sum(row.seen_in_training for row in rows),
        "sources": dict(sorted(Counter(row.source for row in rows).items())),
    }
