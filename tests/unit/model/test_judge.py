"""The supervisor, with a small script in place of the real worker."""

import asyncio
import hashlib
import sys
from pathlib import Path

import pytest

from gate.decide.judge import JudgeInput
from gate.model import judge as module
from gate.model.judge import JudgeNotReady, ModelJudge, NotScored
from gate.model.package import MODEL, TOKENIZER, Card, PackageError, write_card

pytestmark = pytest.mark.anyio

# The score is the number that stands in the request. Words make the worker misbehave.
WORKER = """
import json, sys, time
print("ready", flush=True)
for line in sys.stdin:
    asked = json.loads(line)
    word, number = asked["request"], asked["number"]
    if word == "crash":
        sys.exit(1)
    if word == "hang":
        time.sleep(60)
    if word == "nonsense":
        print("what?", flush=True)
        continue
    if word in ("other", "bool"):
        answer = {"number": number + (word == "other"), "score": 0.5, "whole": True}
        if word == "bool":
            answer["score"] = False
        print(json.dumps(answer), flush=True)
        continue
    if word == "error":
        print(json.dumps({"number": number, "error": "TypeError"}), flush=True)
        continue
    if word.startswith("slow"):
        time.sleep(0.3)
        word = word[4:]
    print(json.dumps({"number": number, "score": float(word), "whole": True}), flush=True)
"""


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    files = {}
    for name in (MODEL, TOKENIZER):
        (tmp_path / name).write_bytes(name.encode())
        files[name] = hashlib.sha256(name.encode()).hexdigest()
    card = Card(
        version="test-1",
        budget=(96, 64, 64, 128, 512),
        around_origins=True,
        allow=0.2,
        block=0.8,
        f1_cut=0.5,
        files=files,
    )
    write_card(tmp_path, card)
    return tmp_path


@pytest.fixture
def command(tmp_path: Path) -> list[str]:
    (tmp_path / "worker.py").write_text(WORKER)
    return [sys.executable, "-I", str(tmp_path / "worker.py")]


def request(text: str) -> JudgeInput:
    return JudgeInput(text, None, "t", "", {}, [], [])


async def until_ready(judge: ModelJudge) -> None:
    async with asyncio.timeout(10):
        while not judge.ready:
            await asyncio.sleep(0.01)


async def test_scores_carry_the_version(folder: Path, command: list[str]) -> None:
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)

        score = await judge.score(request("0.25"))

        assert (score.value, score.model_version) == (0.25, "test-1")
        assert judge.thresholds.allow == 0.2


async def test_calls_at_the_same_time_get_their_own_score(folder: Path, command: list[str]) -> None:
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)
        wanted = [n / 100 for n in range(50)]

        scores = await asyncio.gather(*(judge.score(request(str(n))) for n in wanted))

        assert [score.value for score in scores] == wanted


async def test_a_call_given_up_does_not_shift_the_answers(folder: Path, command: list[str]) -> None:
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await judge.score(request("slow0.9"))

        assert (await judge.score(request("0.1"))).value == 0.1


async def test_not_ready_before_the_worker_is(folder: Path, command: list[str]) -> None:
    judge = ModelJudge(folder, command=command)

    with pytest.raises(JudgeNotReady):
        await judge.score(request("0.1"))


@pytest.mark.parametrize("word", ["crash", "hang", "nonsense", "other", "bool"])
async def test_a_broken_worker_is_replaced(
    folder: Path, command: list[str], word: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "HANG_SECONDS", 0.2)
    monkeypatch.setattr(module, "FIRST_PAUSE", 0.01)
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)
        with pytest.raises((ValueError, TimeoutError, ConnectionError)):
            await judge.score(request(word))
        assert not judge.ready

        await until_ready(judge)

        assert (await judge.score(request("0.3"))).value == 0.3


async def test_a_text_that_cannot_be_scored_does_not_stop_the_worker(
    folder: Path, command: list[str]
) -> None:
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)
        worker = judge._worker

        with pytest.raises(NotScored, match="TypeError"):
            await judge.score(request("error"))

        assert (await judge.score(request("0.3"))).value == 0.3
        assert judge._worker is worker


async def test_a_worker_that_cannot_be_started_is_tried_again(
    folder: Path, command: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "FIRST_PAUSE", 0.01)
    program = tmp_path / "later"
    async with ModelJudge(folder, command=[str(program), *command[1:]]) as judge:
        await asyncio.sleep(0.05)
        assert not judge.ready

        program.symlink_to(command[0])
        await until_ready(judge)

        assert (await judge.score(request("0.3"))).value == 0.3


async def test_the_supervisor_goes_on_after_any_error(
    folder: Path, command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(judge: ModelJudge) -> None:
        raise RuntimeError("a mistake in the program")

    monkeypatch.setattr(module, "FIRST_PAUSE", 0.01)
    with monkeypatch.context() as broken:
        broken.setattr(ModelJudge, "_run_worker", fail)
        judge = ModelJudge(folder, command=command)
        await judge.__aenter__()
        await asyncio.sleep(0.05)
        assert not judge.ready
    try:
        await until_ready(judge)
    finally:
        await judge.__aexit__()


async def test_leaving_works_after_the_supervisor_has_failed(
    folder: Path, command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(judge: ModelJudge) -> None:
        raise RuntimeError("a mistake in the program")

    monkeypatch.setattr(ModelJudge, "_supervise", fail)
    async with ModelJudge(folder, command=command) as judge:
        await asyncio.sleep(0.01)
        assert not judge.ready


async def test_a_worker_that_never_starts_is_tried_with_longer_pauses(
    folder: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(module, "FIRST_PAUSE", 0.01)
    monkeypatch.setattr(module, "LONGEST_PAUSE", 0.05)
    async with ModelJudge(folder, command=[sys.executable, "-I", "-c", ""]) as judge:
        async with asyncio.timeout(10):
            while len(caplog.records) < 4:
                await asyncio.sleep(0.01)
        assert not judge.ready

    pauses = [record.args[0] for record in caplog.records if isinstance(record.args, tuple)]
    assert pauses[:4] == [0.01, 0.02, 0.04, 0.05]


async def test_the_worker_ends_with_the_judge(folder: Path, command: list[str]) -> None:
    async with ModelJudge(folder, command=command) as judge:
        await until_ready(judge)
        worker = judge._worker
        assert worker is not None

    assert worker.returncode is not None


def test_a_changed_model_is_refused(folder: Path) -> None:
    (folder / MODEL).write_bytes(b"another model")

    with pytest.raises(PackageError, match=r"model\.onnx is not the file"):
        ModelJudge(folder)


def test_a_folder_without_a_model_is_refused(tmp_path: Path) -> None:
    with pytest.raises(PackageError, match="no usable model"):
        ModelJudge(tmp_path / "nothing")
