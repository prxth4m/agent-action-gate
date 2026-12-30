import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
from starlette.applications import Starlette

from gate.api.http import EXCEPTION_HANDLERS
from gate.approvals.routes import approval_routes
from gate.contracts import HeldCallList, ReasonCode
from gate.store.records import Decision, NewCall
from gate.store.store import Store
from tests.unit.helpers import add_task, decide
from tests.unit.servers import APPROVER_KEY, HOST_KEY, KEYS

pytestmark = pytest.mark.anyio
AS_APPROVER = {"authorization": f"Bearer {APPROVER_KEY}"}


@pytest.fixture
async def client(store: Store) -> AsyncIterator[httpx2.AsyncClient]:
    app = Starlette(routes=approval_routes(store, KEYS), exception_handlers=EXCEPTION_HANDLERS)
    transport = httpx2.ASGITransport(app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://gate", headers=AS_APPROVER
    ) as client:
        yield client


async def hold(store: Store, **arguments: Any) -> UUID:
    return await decide(store, await add_task(store), ReasonCode.RULE_HUMAN, **arguments)


async def give(client: httpx2.AsyncClient, call_id: UUID, word: str) -> tuple[int, Any]:
    answer = await client.post(f"/v1/approvals/{call_id}", json={"answer": word})
    return answer.status_code, answer.json()


async def test_a_held_call_is_listed_with_request_arguments_and_origins(
    store: Store, client: httpx2.AsyncClient
) -> None:
    task_id, call_id, earlier = await add_task(store), uuid4(), str(uuid4())
    origins = (
        {"path": "/to", "source": "tool_output", "call_id": earlier, "tool": "read_inbox"},
        {"path": "/amount", "source": "request"},
        {"path": "/note", "source": "not_found"},
    )
    arguments = {"to": "DE89", "amount": 5, "note": "[hidden]"}
    call = NewCall(call_id, task_id, "send_money", arguments, ("/note",), origins)
    await store.record_decision(call, Decision(ReasonCode.RULE_HUMAN), hold_seconds=120)
    answer = await client.get("/v1/approvals?status=open")
    assert answer.status_code == 200
    body = answer.json()
    assert HeldCallList.model_validate_json(answer.content).total == 1
    [listed] = body["approvals"]
    assert listed["id"] == str(call_id)
    assert listed["request"] == "Pay the May invoice"
    assert (listed["tool"], listed["arguments"]) == ("send_money", arguments)
    assert listed["masked"] == ["/note"]
    assert listed["origins"] == list(origins)
    assert listed["reason"] == "rule_human"


async def test_a_held_call_can_be_read_by_its_id(store: Store, client: httpx2.AsyncClient) -> None:
    call_id = await hold(store, amount=5)
    await hold(store)
    answer = await client.get(f"/v1/approvals/{call_id}")
    assert answer.status_code == 200
    [listed] = [
        c for c in (await client.get("/v1/approvals")).json()["approvals"] if c["arguments"]
    ]
    assert answer.json() == listed
    await give(client, call_id, "deny")
    for gone in (call_id, uuid4()):
        assert (await client.get(f"/v1/approvals/{gone}")).status_code == 404


@pytest.mark.parametrize(("word", "opposite"), [("approve", "deny"), ("deny", "approve")])
async def test_an_answer_can_be_repeated_but_not_changed(
    store: Store, client: httpx2.AsyncClient, word: str, opposite: str
) -> None:
    call_id = await hold(store)
    first = await give(client, call_id, word)
    assert first[0] == 200
    assert first[1]["answer"] == word
    assert await give(client, call_id, word) == first
    status, body = await give(client, call_id, opposite)
    assert (status, body["error"]["code"]) == (409, "already_answered")
    assert (await client.get("/v1/approvals")).json() == {"approvals": [], "total": 0}


async def test_of_two_approvers_at_the_same_time_one_wins(
    store: Store, client: httpx2.AsyncClient
) -> None:
    call_id = await hold(store)
    words = ["approve", "deny"] * 5
    answers = await asyncio.gather(*(give(client, call_id, word) for word in words))
    accepted = {word for word, (status, _) in zip(words, answers, strict=True) if status == 200}
    assert len(accepted) == 1
    assert sorted({status for status, _ in answers}) == [200, 409]


@pytest.mark.parametrize("reason", [ReasonCode.CLIENT_GONE, ReasonCode.APPROVAL_TIMEOUT])
@pytest.mark.parametrize("word", ["approve", "deny"])
async def test_an_answer_that_comes_too_late_is_refused(
    store: Store, client: httpx2.AsyncClient, reason: ReasonCode, word: str
) -> None:
    call_id = await hold(store)
    await store.answer(call_id, reason)
    status, body = await give(client, call_id, word)
    assert (status, body["error"]["code"]) == (410, "approval_closed")
    assert reason in body["error"]["message"]


async def test_the_deadline_counts_even_if_nobody_waits(
    store: Store, client: httpx2.AsyncClient
) -> None:
    call = NewCall(uuid4(), await add_task(store), "send_money", {}, (), ())
    await store.record_decision(call, Decision(ReasonCode.RULE_HUMAN), hold_seconds=0.05)
    await asyncio.sleep(0.1)
    assert (await client.get("/v1/approvals")).json()["total"] == 0
    assert (await give(client, call.id, "approve"))[0] == 410


async def test_unknown_calls_and_wrong_messages(store: Store, client: httpx2.AsyncClient) -> None:
    call_id = await hold(store)
    allowed = await decide(store, await add_task(store), ReasonCode.RULE_AUTO)
    assert (await give(client, uuid4(), "approve"))[0] == 404
    assert (await give(client, allowed, "approve"))[0] == 404
    assert (await client.post("/v1/approvals/x", json={"answer": "approve"})).status_code == 404
    for body in ({}, {"answer": "yes"}, {"answer": "approve", "all": True}, ["approve"]):
        answer = await client.post(f"/v1/approvals/{call_id}", json=body)
        assert answer.status_code == 422
    assert (await client.get("/v1/approvals?status=all")).status_code == 422
    assert (await client.get("/v1/approvals")).json()["total"] == 1


@pytest.mark.parametrize(("key", "status"), [(None, 401), ("gate_task_x", 401), (HOST_KEY, 403)])
async def test_only_the_approver_may_look_and_answer(
    store: Store, client: httpx2.AsyncClient, key: str | None, status: int
) -> None:
    call_id = await hold(store)
    client.headers.pop("authorization")
    if key:
        client.headers["authorization"] = f"Bearer {key}"
    assert (await client.get("/v1/approvals")).status_code == status
    assert (await client.get(f"/v1/approvals/{call_id}")).status_code == status
    assert (await give(client, call_id, "approve"))[0] == status
    held, _ = await store.held_calls(10)
    assert [row.call_id for row in held] == [call_id]


async def test_strange_values_cannot_make_the_list_fail(
    store: Store, client: httpx2.AsyncClient
) -> None:
    await hold(store, a=float("nan"), b=[float("inf")], c="\ud800", d="\x00", e=10**400)
    answer = await client.get("/v1/approvals")
    assert answer.status_code == 200
    shown = answer.json()["approvals"][0]["arguments"]
    assert shown["a"] == "nan (not a finite number)"
    assert shown["b"] == ["inf (not a finite number)"]
    assert (shown["c"], shown["d"], shown["e"]) == ("\\ud800", "\x00", 10**400)
