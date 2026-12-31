"""The database is there but does not answer."""

import asyncio
import time
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest

import gate.store.store
from gate.contracts import ReasonCode
from gate.store.audit import verify
from gate.store.records import Decision, ForwardState
from gate.store.store import Store, StoreUnavailable
from tests.unit.helpers import add_task, decide, new_call
from tests.unit.relay import Relay
from tests.unit.store.test_store import state_of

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


async def test_every_operation_ends_within_a_second(relay: Relay, far_store: Store) -> None:
    task_id = await add_task(far_store)
    relay.go_silent()
    start = time.monotonic()
    work = [
        far_store.task_by_token(task_id.bytes),
        far_store.history(task_id),
        decide(far_store, task_id, ReasonCode.RULE_AUTO),
        far_store.heartbeat(),
    ]
    results = await asyncio.gather(*work, return_exceptions=True)
    assert all(isinstance(result, StoreUnavailable) for result in results)
    assert time.monotonic() - start < 1.5
    relay.answer_again()
    await decide(far_store, task_id, ReasonCode.RULE_AUTO)


async def test_a_cancelled_operation_does_not_wait_for_the_database(
    relay: Relay, far_store: Store
) -> None:
    task_id = await add_task(far_store)
    relay.go_silent()
    work = asyncio.create_task(far_store.history(task_id))
    await asyncio.sleep(0.1)
    start = time.monotonic()
    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert time.monotonic() - start < 0.5


@pytest.mark.parametrize(
    ("reason", "before", "after"),
    [
        (ReasonCode.RULE_AUTO, "forwarding", "not_forwarded"),
        (ReasonCode.JUDGE_HOLD, "waiting", "blocked"),
    ],
)
async def test_a_decision_whose_confirmation_is_lost_does_not_stay_under_way(
    relay: Relay,
    far_store: Store,
    database: str,
    monkeypatch: pytest.MonkeyPatch,
    reason: ReasonCode,
    before: str,
    after: str,
) -> None:
    call = new_call(await add_task(far_store))
    relay.go_silent(at=b"COMMIT")
    with pytest.raises(StoreUnavailable):
        await far_store.record_decision(call, Decision(reason), hold_seconds=120)
    assert state_of(database, call.id) == before  # it was stored after all
    relay.answer_again()
    await far_store.heartbeat()
    assert state_of(database, call.id) == after
    assert call.id in far_store._doubtful  # a given-up write may still arrive, so look again
    monkeypatch.setattr(gate.store.store, "DOUBT_SECONDS", 0.0)
    await far_store.heartbeat()
    assert not far_store._doubtful
    assert (await verify(database)).problem is None


async def test_after_an_outage_the_other_gates_get_time_to_report(
    store: Store, other_store: Store, database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    call_id = await decide(store, await add_task(store), ReasonCode.RULE_AUTO)
    # Both have been running for a while. Then nobody can write a heartbeat for a long time.
    other_store._others_may_be_late_until = 0.0
    monkeypatch.setattr(gate.store.store, "DEAD_AFTER", gate.store.store.DEAD_AFTER / 20)
    await asyncio.sleep(0.4)
    await other_store.heartbeat()
    assert state_of(database, call_id) == "forwarding"
    await store.heartbeat()
    await store.finish_call(call_id, ForwardState.DONE, "paid")
    assert state_of(database, call_id) == "done"
    late = await decide(store, await add_task(store), ReasonCode.RULE_AUTO)
    for _ in range(4):
        await asyncio.sleep(0.15)
        await other_store.heartbeat()
    assert state_of(database, late) == "unknown"


async def test_an_approval_lost_to_another_gate_is_not_called_a_revoked_task(
    store: Store, database: str
) -> None:
    task_id = await add_task(store)
    call_id = await decide(store, task_id, ReasonCode.JUDGE_HOLD)
    await store.answer(call_id, ReasonCode.APPROVAL_GRANTED)
    assert await store.why_lost(call_id) is ReasonCode.STORE_UNAVAILABLE
    await store.revoke_task(task_id)
    assert await store.why_lost(call_id) is ReasonCode.TASK_REVOKED
