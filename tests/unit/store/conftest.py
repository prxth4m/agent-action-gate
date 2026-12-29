from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID, uuid4

import pytest

from gate.contracts import ReasonCode, ToolMode
from gate.store.records import Decision, NewCall
from gate.store.store import Store, init_schema

type AddTask = Callable[..., Awaitable[UUID]]


@pytest.fixture
async def database(empty_database: str) -> str:
    await init_schema(empty_database)
    return empty_database


@pytest.fixture
async def store(database: str) -> AsyncIterator[Store]:
    store = Store(database, uuid4())
    await store.heartbeat()
    yield store
    await store.close()


@pytest.fixture
async def other_store(database: str) -> AsyncIterator[Store]:
    store = Store(database, uuid4())
    await store.heartbeat()
    yield store
    await store.close()


async def add_task(store: Store, ttl_seconds: int = 600) -> UUID:
    task_id = uuid4()
    await store.create_task(
        task_id=task_id,
        token_hash=task_id.bytes,
        request="Pay the May invoice",
        policy=None,
        tools={"send_money": ToolMode.JUDGE},
        ttl_seconds=ttl_seconds,
    )
    return task_id


def new_call(task_id: UUID, **arguments: object) -> NewCall:
    return NewCall(uuid4(), task_id, "send_money", arguments, (), ())


async def decide(store: Store, task_id: UUID, reason: ReasonCode, **arguments: object) -> UUID:
    call = new_call(task_id, **arguments)
    await store.record_decision(call, Decision(reason), hold_seconds=120)
    return call.id
