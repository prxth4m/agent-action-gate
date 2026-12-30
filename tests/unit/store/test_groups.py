"""Writes that wait at the same moment share one transaction (decision 51)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest

from gate.contracts import ReasonCode
from gate.store.audit import verify
from gate.store.records import Decision, ForwardState
from gate.store.session import MOST_AT_ONCE, Connection, Writer
from gate.store.store import Store, StoreUnavailable, TaskClosed
from tests.unit.helpers import add_task, decide, new_call
from tests.unit.relay import Relay
from tests.unit.store.test_store import rows, state_of

pytestmark = pytest.mark.anyio


@pytest.fixture
async def relay(database: str) -> AsyncIterator[Relay]:
    async with Relay(database).running() as relay:
        yield relay


@pytest.fixture
async def far_store(relay: Relay) -> AsyncIterator[Store]:
    store = Store(relay.url, uuid4())
    await store.heartbeat()
    yield store
    relay.answer_again()
    await store.close()


async def test_writes_that_wait_together_share_one_commit(
    relay: Relay, far_store: Store, database: str
) -> None:
    task_id = await add_task(far_store)
    ended = [await decide(far_store, task_id, ReasonCode.RULE_AUTO) for _ in range(5)]
    before = relay.asked.count(b"COMMIT")
    await asyncio.gather(
        *(decide(far_store, task_id, ReasonCode.RULE_AUTO, number=n) for n in range(20)),
        *(far_store.finish_call(call_id, ForwardState.DONE, "paid") for call_id in ended),
    )
    assert relay.asked.count(b"COMMIT") - before == 1
    assert [state_of(database, call_id) for call_id in ended] == ["done"] * 5
    result = await verify(database)
    assert (result.entries, result.problem) == (25, None)


async def test_a_write_that_fails_or_is_refused_takes_back_only_itself(
    store: Store, database: str
) -> None:
    open_task, closed_task = await add_task(store), await add_task(store)
    await store.revoke_task(closed_task)
    twice = new_call(open_task, number=0)
    allowed = Decision(ReasonCode.RULE_AUTO)
    await store.record_decision(twice, allowed, hold_seconds=120)

    calls = [new_call(open_task, number=n) for n in range(1, 7)]
    calls[2], calls[4] = twice, new_call(closed_task)
    results = await asyncio.gather(
        *(store.record_decision(call, allowed, hold_seconds=120) for call in calls),
        return_exceptions=True,
    )

    assert [type(result) for result in results] == [
        *(type(None), type(None), StoreUnavailable, type(None), TaskClosed, type(None))
    ]
    result = await verify(database)
    assert (result.entries, result.problem) == (5, None)
    assert store.errors == 1


async def test_no_write_of_a_group_is_confirmed_before_the_commit(
    relay: Relay, far_store: Store, database: str
) -> None:
    task_id = await add_task(far_store)
    done = await decide(far_store, task_id, ReasonCode.RULE_AUTO)
    calls = [new_call(task_id, number=n) for n in range(3)]
    first = asyncio.create_task(far_store.record_decision(calls[0], AUTO, hold_seconds=120))
    await asyncio.sleep(0)
    # From here on the commit of the second transaction is not answered.
    others = [
        asyncio.create_task(far_store.record_decision(call, AUTO, hold_seconds=120))
        for call in calls[1:]
    ]
    report = asyncio.create_task(far_store.finish_call(done, ForwardState.DONE, "paid"))
    await first
    relay.go_silent(at=b"COMMIT")
    results = await asyncio.gather(*others, report, return_exceptions=True)
    assert [type(result) for result in results] == [StoreUnavailable] * 3

    # The calls were not made, and the end of the earlier call is not forgotten.
    relay.answer_again()
    await far_store.heartbeat()
    assert [state_of(database, call.id) for call in calls] == [
        *("forwarding", "not_forwarded", "not_forwarded")
    ]
    assert state_of(database, done) == "done"
    assert (await verify(database)).problem is None


async def test_the_end_of_a_call_is_kept_until_the_group_is_committed(
    store: Store, database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = await add_task(store)
    call_id = await decide(store, task_id, ReasonCode.RULE_AUTO)
    first = asyncio.create_task(decide(store, task_id, ReasonCode.RULE_AUTO))
    await asyncio.sleep(0)

    async def lose_the_connection(conn: Connection) -> None:
        await conn.close()

    results = await asyncio.gather(
        store.finish_call(call_id, ForwardState.DONE, "paid"),
        store._writer.locked(lose_the_connection),
        return_exceptions=True,
    )
    await first
    assert [type(result) for result in results] == [StoreUnavailable] * 2
    assert state_of(database, call_id) == "forwarding"
    # The next decision of the task has to know this result.
    assert [call.result_excerpt for call in await store.history(task_id)] == ["paid"]
    assert state_of(database, call_id) == "done"


async def test_a_write_nobody_waits_for_any_more_is_left_out(store: Store, database: str) -> None:
    task_id = await add_task(store)
    works = [asyncio.create_task(decide(store, task_id, ReasonCode.RULE_AUTO)) for _ in range(4)]
    await asyncio.sleep(0)
    works[2].cancel()
    results = await asyncio.gather(*works, return_exceptions=True)
    assert isinstance(results[2], asyncio.CancelledError)
    assert len(rows(database, "SELECT * FROM log")) == 3


async def test_a_group_is_not_larger_than_allowed(database: str) -> None:
    writer = Writer(database)

    async def write(conn: Connection) -> int:
        cursor = await conn.execute("SELECT txid_current() AS id")
        row: Any = await cursor.fetchone()
        return int(row["id"])

    running = await asyncio.gather(*(writer.locked(write) for _ in range(2 * MOST_AT_ONCE + 1)))
    await writer.close()
    sizes = [running.count(id_) for id_ in dict.fromkeys(running)]
    assert sizes == [MOST_AT_ONCE, MOST_AT_ONCE, 1]


async def test_two_gates_with_groups_never_wait_for_each_other(
    store: Store, other_store: Store, database: str
) -> None:
    """Ends of calls and answers change the same rows, in groups and in any order."""
    tasks = [await add_task(store) for _ in range(6)]
    for _ in range(10):
        held = await asyncio.gather(
            *(decide(store, task_id, ReasonCode.JUDGE_HOLD) for task_id in tasks)
        )
        under_way = await asyncio.gather(
            *(decide(other_store, task_id, ReasonCode.RULE_AUTO) for task_id in tasks)
        )
        await asyncio.gather(
            *(other_store.answer(call_id, ReasonCode.APPROVAL_GRANTED) for call_id in held),
            *(store.answer(call_id, ReasonCode.APPROVAL_DENIED) for call_id in reversed(held)),
            *(other_store.finish_call(id_, ForwardState.DONE, "x") for id_ in under_way),
            store.heartbeat(),
            other_store.heartbeat(),
        )
        claimed = await asyncio.gather(
            *(store.claim_approved(call_id) for call_id in held for _ in range(2))
        )
        answers = [await store.current_answer(call_id) for call_id in held]
        granted = [answer.reason is ReasonCode.APPROVAL_GRANTED for answer in answers if answer]
        assert sum(claimed) == sum(granted)
    assert store.errors == other_store.errors == 0
    result = await verify(database)
    assert (result.entries, result.problem) == (180, None)


AUTO = Decision(ReasonCode.RULE_AUTO)


async def test_a_lost_connection_is_never_taken_for_a_commit(store: Store) -> None:
    async def lose_the_connection(conn: Connection) -> None:
        await conn.close()

    with pytest.raises(StoreUnavailable):
        await store._writer.locked(lose_the_connection)
