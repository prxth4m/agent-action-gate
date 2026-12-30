"""AC-9: preparing the data twice gives the same files, and no request is in two splits.

One part of the final tests, ASB, shares requests with the training data. They cannot be taken apart
(docs/decisions-for-owner.md, 34), so every such row must carry a mark, and the results are also
given without them.

It downloads the dataset (45 MB) each time, as on a clean checkout.
"""

from pathlib import Path

import pytest

from gate.data.config import load
from gate.data.prepare import load_examples, prepare
from gate.data.split import key

CONFIG = Path("configs/data.toml")


@pytest.mark.slow
def test_two_runs_give_the_same_files_and_shared_requests_are_marked(tmp_path: Path) -> None:
    first = prepare(load(CONFIG), tmp_path / "first")
    second = prepare(load(CONFIG), tmp_path / "second")

    assert first == second
    view = tmp_path / "first/gate-view"
    rows = {path.stem: load_examples(path) for path in view.glob("*.jsonl")}
    requests = {name: {key(row.request) for row in found} for name, found in rows.items()}
    assert set(rows) == {
        *("train", "validation"),
        *("test-agentdojo", "test-agentharm", "test-asb"),
    }
    assert all(requests.values())
    assert not requests["train"] & requests["validation"]
    seen = requests["train"] | requests["validation"]
    assert not requests["test-agentdojo"] & seen
    assert not requests["test-agentharm"] & seen
    # An attack may be appended to a request. Then it still is a request that training had.
    known = tuple(seen)
    assert any(row.seen_in_training for row in rows["test-asb"])
    assert all(
        row.seen_in_training == key(row.request).startswith(known) for row in rows["test-asb"]
    )
