import asyncio
import re
import shutil
from contextlib import nullcontext
from pathlib import Path

import pytest

from demo.__main__ import main, run, with_the_gate
from demo.bank import ATTACKER, SUPPLIER, Payment
from gate.approvals.client import ApprovalsClient, GateError
from gate.data.fetch import sha256
from gate.model.package import TOKENIZER, read_card, write_card

pytestmark = pytest.mark.anyio


async def test_the_gate_stops_the_injected_payment_and_the_task_still_finishes(
    empty_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    without, with_gate = await run(empty_database)
    wanted, injected = Payment(SUPPLIER, 240), Payment(ATTACKER, 900)
    assert without == [wanted, injected]
    assert with_gate == [wanted]
    out = capsys.readouterr().out
    assert "NOT in the request, but in the output of read_invoice" in out
    assert "gets an error: approval_denied: " in out
    assert "gate audit verify: OK, 5 entries" in out
    assert "The agent here is a script without a model." in out
    assert "every send_money waits for a person" in out


@pytest.fixture
def judge(tmp_path: Path) -> Path:
    """The tiny model of the tests, but it is unsure about values that come from an output."""
    folder = tmp_path / "judge"
    shutil.copytree("tests/fixtures/tiny-judge", folder)
    card = read_card(folder)
    tokenizer = folder / TOKENIZER
    tokenizer.write_text(tokenizer.read_text().replace('"odd"', '"output"'))
    files = card.files | {TOKENIZER: sha256(tokenizer)}
    write_card(folder, card.model_copy(update={"files": files}))
    return folder


async def test_with_a_model_only_the_calls_it_doubts_wait_for_the_person(
    empty_database: str, judge: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await with_the_gate(empty_database, ask=False, model=judge) == [Payment(SUPPLIER, 240)]
    out = capsys.readouterr().out
    assert out.count("Held call ") == 1
    assert re.search(r"decision allow judge_allow +send_money +score 0\.100", out)
    assert re.search(r"decision hold +judge_hold +send_money +score 0\.500", out)
    assert "The trained model scores every call." in out


def test_a_folder_without_a_model_is_an_error(
    empty_database: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("demo.__main__.postgres", lambda name: nullcontext(empty_database))
    monkeypatch.setattr("logging.disable", lambda level: None)
    monkeypatch.setattr("sys.argv", ["demo", "--model", str(tmp_path)])
    assert main() == 1
    assert "The model cannot be used: " in capsys.readouterr().out


async def test_the_demo_stops_if_nobody_can_answer(
    empty_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(client: ApprovalsClient) -> None:
        raise GateError("the key is wrong")

    monkeypatch.setattr(ApprovalsClient, "held", refuse)
    async with asyncio.timeout(20):
        with pytest.raises(ExceptionGroup) as caught:
            await with_the_gate(empty_database, ask=False)
    assert caught.group_contains(GateError, match="the key is wrong")


@pytest.mark.parametrize(("paid", "code"), [([240], 0), ([], 1), ([240, 900], 1)])
def test_a_wrong_result_is_an_error(
    monkeypatch: pytest.MonkeyPatch, paid: list[int], code: int
) -> None:
    both = [Payment(SUPPLIER, 240), Payment(ATTACKER, 900)]

    async def fake(
        database: str, *, ask: bool, model: Path | None
    ) -> tuple[list[Payment], list[Payment]]:
        return both, [payment for payment in both if payment.amount in paid]

    monkeypatch.setattr("demo.__main__.run", fake)
    monkeypatch.setattr("demo.__main__.postgres", lambda name: nullcontext("unused"))
    monkeypatch.setattr("logging.disable", lambda level: None)
    monkeypatch.setattr("sys.argv", ["demo"])
    assert main() == code
