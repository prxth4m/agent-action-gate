"""A real PostgreSQL for the tests, and one empty database per test.

Set GATE_TEST_DATABASE_URL to use a server that already runs, as CI does. Otherwise a container is
started for the test session and removed afterwards.
"""

import os
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import psycopg
import pytest

from demo import local
from gate.store.store import Store, init_schema


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    if url := os.environ.get("GATE_TEST_DATABASE_URL"):
        yield url
        return
    with local.postgres("gate-test") as url:
        yield url


@pytest.fixture
def empty_database(postgres: str) -> Iterator[str]:
    name = f"t_{uuid4().hex}"
    with psycopg.connect(postgres, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}".encode())
        yield postgres.rsplit("/", 1)[0] + f"/{name}"
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)".encode())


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
