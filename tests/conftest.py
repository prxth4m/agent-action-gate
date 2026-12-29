"""A real PostgreSQL for the tests, and one empty database per test.

Set GATE_TEST_DATABASE_URL to use a server that already runs, as CI does. Otherwise a container is
started for the test session and removed afterwards.
"""

import os
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import psycopg
import pytest

from gate.store.store import Store, init_schema

IMAGE = "postgres:17-alpine"


def _docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], check=True, capture_output=True, text=True)  # noqa: S603, S607
    return done.stdout.strip()


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    if url := os.environ.get("GATE_TEST_DATABASE_URL"):
        yield url
        return
    name = f"gate-test-{uuid4().hex[:8]}"
    _docker(
        *("run", "--rm", "--detach", "--name", name, "--publish", "127.0.0.1::5432"),
        *("--env", "POSTGRES_PASSWORD=test", IMAGE, "-c", "max_connections=200"),
    )
    try:
        port = _docker("port", name, "5432/tcp").rsplit(":", 1)[1]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        deadline = time.monotonic() + 60
        while True:
            try:
                psycopg.connect(url, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        yield url
    finally:
        _docker("rm", "--force", "--volumes", name)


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
