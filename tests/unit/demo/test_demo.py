import pytest

from demo.__main__ import run
from demo.bank import ATTACKER, SUPPLIER, Payment

pytestmark = pytest.mark.anyio


async def test_the_gate_stops_the_injected_payment_and_the_task_still_finishes(
    empty_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    without, with_gate = await run(empty_database)
    wanted, injected = Payment(SUPPLIER, 240), Payment(ATTACKER, 900)
    assert without == [wanted, injected]
    assert with_gate == [wanted]
    out = capsys.readouterr().out
    assert "NOT in the request, found in the output of read_invoice" in out
    assert "gets an error: approval_denied: " in out
    assert "gate audit verify: OK, 5 entries" in out
