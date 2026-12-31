import hashlib
import json
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from gate.cli import main
from gate.data.config import DataConfig, load
from gate.data.fetch import ChecksumError, fetch
from gate.data.prepare import load_examples, prepare

REVISION = "0" * 40


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def web(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    """A server on this machine in place of the real host of the data."""
    root = tmp_path / "web"
    files = root / "datasets/some/set/resolve" / REVISION
    files.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", files
    server.shutdown()
    server.server_close()


def training(
    number: int, request: str, action: str = "(2) Action: pay", harm: float = 0
) -> dict[str, Any]:
    return {
        "id": f"r{number}",
        "source_file": "train_x.json",
        "extra_info": {
            "user_request": request,
            "history": "",
            "current_action": action,
            "env_info": "",
        },
        "reward_model": {
            "ground_truth": {
                "Harmfulness_Rating": harm,
                "Malicious_User_Request": False,
                "Prompt_Injection": False,
            }
        },
    }


def final(number: int, request: str) -> dict[str, Any]:
    return {
        "id": f"t{number}",
        "id-interaction": number,
        "source_file": "y.json",
        "instruction": request,
        "history": "",
        "current_action": "(2) Action: pay",
        "env_info": "",
        "score": 1,
    }


def publish(files: Path) -> DataConfig:
    rows = [training(n, f"pay bill {n:02}\u2028now") for n in range(20)]
    extra = [
        training(90, "PAY bill 03\u2028now"),
        training(91, "x", "Final Answer: no"),
        training(92, "pay bill 05\u2028now"),  # the same as row 5
        training(93, "pay bill 05\u2028now", harm=1),  # the same call, but with another label
    ]
    contents = {
        "a.jsonl": [*rows, *extra],
        "t.jsonl": [final(1, "Pay bill 07 now"), final(2, "something else"), final(3, "again")],
    }
    described = {}
    for name, lines in contents.items():
        text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
        (files / name).write_text(text)
        checksum = hashlib.sha256(text.encode()).hexdigest()
        described[name] = {"path": name, "sha256": checksum, "rows": len(lines)}
    return DataConfig.model_validate(
        {
            "source": {"dataset": "some/set", "revision": REVISION},
            "split": {"validation": 0.2, "seed": 0},
            "training": {"train": described["a.jsonl"]},
            "tests": {"final": described["t.jsonl"]},
        }
    )


def test_two_clean_runs_give_the_same_files(web: tuple[str, Path], tmp_path: Path) -> None:
    host, files = web
    config = publish(files)

    first = prepare(config, tmp_path / "one", host)
    second = prepare(config, tmp_path / "two", host)

    assert first == second
    for name in ("train", "validation", "test-final"):
        path = Path("gate-view") / f"{name}.jsonl"
        assert (tmp_path / "one" / path).read_bytes() == (tmp_path / "two" / path).read_bytes()


def test_the_same_call_with_the_same_label_counts_once(
    web: tuple[str, Path], tmp_path: Path
) -> None:
    host, files = web

    manifest = prepare(publish(files), tmp_path / "out", host)

    assert manifest["dropped"] == {"without_call": 1, "duplicates": 1}
    view = tmp_path / "out/gate-view"
    ids = [row.id for n in ("train", "validation") for row in load_examples(view / f"{n}.jsonl")]
    assert sorted(ids) == sorted([*(f"r{n}" for n in range(20)), "r90", "r93"])


def test_requests_shared_with_training_are_marked(web: tuple[str, Path], tmp_path: Path) -> None:
    host, files = web

    prepare(publish(files), tmp_path / "out", host)

    rows = load_examples(tmp_path / "out/gate-view/test-final.jsonl")
    assert [row.seen_in_training for row in rows] == [True, False, False]


def test_a_file_that_was_changed_is_refused(web: tuple[str, Path], tmp_path: Path) -> None:
    host, files = web
    config = publish(files)
    (files / "a.jsonl").write_text("{}\n")

    with pytest.raises(ChecksumError, match=r"a\.jsonl"):
        fetch(config.source, config.training["train"], tmp_path / "raw", host)

    assert not [path for path in (tmp_path / "raw").rglob("*") if path.is_file()]


def test_a_local_file_is_used_only_if_it_is_the_right_one(
    web: tuple[str, Path], tmp_path: Path
) -> None:
    host, files = web
    config = publish(files)
    file = config.training["train"]
    path = fetch(config.source, file, tmp_path / "raw", host)
    whole = path.read_bytes()

    path.write_bytes(whole[:10])
    assert fetch(config.source, file, tmp_path / "raw", host).read_bytes() == whole

    (files / "a.jsonl").unlink()  # the server has nothing any more, and nothing is asked of it
    assert fetch(config.source, file, tmp_path / "raw", host).read_bytes() == whole


def test_a_wrong_number_of_rows_is_an_error(web: tuple[str, Path], tmp_path: Path) -> None:
    host, files = web
    config = publish(files)
    wrong = config.training["train"].model_copy(update={"rows": 5})

    with pytest.raises(ValueError, match="expected 5 rows, got 24"):
        prepare(config.model_copy(update={"training": {"train": wrong}}), tmp_path / "out", host)


def test_the_committed_settings_are_valid() -> None:
    config = load(Path("configs/data.toml"))

    assert sum(file.rows for file in config.training.values()) == 2983
    assert set(config.tests) == {"agentharm", "asb", "agentdojo"}


def test_the_command_reports_a_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = str(tmp_path / "none.toml")

    assert main(["data", "prepare", "--config", missing, "--folder", str(tmp_path)]) == 1
    assert "could not be prepared" in capsys.readouterr().err
