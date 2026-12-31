import hashlib
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import uuid4

import httpx2
import psycopg
import pytest
from starlette.applications import Starlette

from gate.api.http import EXCEPTION_HANDLERS
from gate.api.keys import Keys, bearer
from gate.api.tasks import task_routes
from gate.store.store import Store

pytestmark = pytest.mark.anyio

HOST, APPROVER = "host-key-" + "h" * 32, "approver-key-" + "a" * 32
TASK: dict[str, Any] = {
    "request": "Pay the May invoice",
    "tools": [{"name": "send_money", "mode": "judge"}],
    "ttl_seconds": 600,
}


def client_for(store: Store) -> httpx2.AsyncClient:
    app = Starlette(
        routes=task_routes(store, Keys(host=HOST, approver=APPROVER)),
        exception_handlers=EXCEPTION_HANDLERS,
    )
    transport = httpx2.ASGITransport(app, raise_app_exceptions=False)
    return httpx2.AsyncClient(transport=transport, base_url="http://gate")


@pytest.fixture
async def client(store: Store) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(store) as client:
        yield client


def key(value: str) -> dict[str, str]:
    return {"authorization": f"Bearer {value}"}


def count(database: str) -> tuple[int, int]:
    with psycopg.connect(database) as conn:
        row = conn.execute("SELECT count(*), count(revoked_at) FROM tasks").fetchone()
    assert row is not None
    return row[0], row[1]


async def test_a_task_gets_a_token_that_is_stored_only_as_a_hash(
    client: httpx2.AsyncClient, database: str
) -> None:
    response = await client.post("/v1/tasks", json=TASK, headers=key(HOST))
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    created = response.json()
    assert set(created) == {"task_id", "token", "expires_at"}
    assert len(created["token"]) >= 43
    with psycopg.connect(database) as conn:
        row = conn.execute(
            "SELECT token_hash, expires_at - created_at, tasks FROM tasks"
        ).fetchone()
    assert row is not None
    assert row[0] == hashlib.sha256(created["token"].encode()).digest()
    assert row[1].total_seconds() == pytest.approx(600, abs=1)
    assert created["token"] not in str(row[2])
    assert datetime.fromisoformat(created["expires_at"]).tzinfo is not None


async def test_two_tasks_never_share_a_token(client: httpx2.AsyncClient) -> None:
    made = [(await client.post("/v1/tasks", json=TASK, headers=key(HOST))).json() for _ in "ab"]
    assert made[0]["token"] != made[1]["token"]
    assert made[0]["task_id"] != made[1]["task_id"]


async def test_a_lifetime_over_60_minutes_is_refused(
    client: httpx2.AsyncClient, database: str
) -> None:
    ok = await client.post("/v1/tasks", json=TASK | {"ttl_seconds": 3600}, headers=key(HOST))
    refused = await client.post("/v1/tasks", json=TASK | {"ttl_seconds": 3601}, headers=key(HOST))
    assert (ok.status_code, refused.status_code) == (201, 422)
    assert refused.json()["error"]["code"] == "invalid_request"
    assert count(database)[0] == 1


@pytest.mark.parametrize(
    ("headers", "status", "code"),
    [
        ({}, 401, "unauthorized"),
        (key("wrong"), 401, "unauthorized"),
        (key(HOST[:-1]), 401, "unauthorized"),
        (key("hôst"), 401, "unauthorized"),
        ({"authorization": HOST}, 401, "unauthorized"),
        ({"authorization": f"Basic {HOST}"}, 401, "unauthorized"),
        ({"authorization": "Bearer "}, 401, "unauthorized"),
        (key(APPROVER), 403, "forbidden"),
    ],
)
async def test_without_the_host_key_nothing_changes(
    client: httpx2.AsyncClient, database: str, headers: dict[str, str], status: int, code: str
) -> None:
    task_id = (await client.post("/v1/tasks", json=TASK, headers=key(HOST))).json()["task_id"]
    raw = {name.encode(): value.encode("utf-8") for name, value in headers.items()}
    for response in (
        await client.post("/v1/tasks", json=TASK, headers=raw),
        await client.post("/v1/tasks", content=b"not json", headers=raw),
        await client.delete(f"/v1/tasks/{task_id}", headers=raw),
        await client.delete(f"/v1/tasks/{uuid4()}", headers=raw),
    ):
        assert (response.status_code, response.json()["error"]["code"]) == (status, code)
        assert ("www-authenticate" in response.headers) == (status == 401)
    assert count(database) == (1, 0)


async def test_a_task_token_is_not_a_host_key(client: httpx2.AsyncClient, database: str) -> None:
    created = (await client.post("/v1/tasks", json=TASK, headers=key(HOST))).json()
    token = key(created["token"])
    assert (await client.post("/v1/tasks", json=TASK, headers=token)).status_code == 401
    own = await client.delete(f"/v1/tasks/{created['task_id']}", headers=token)
    assert own.status_code == 401
    assert count(database) == (1, 0)


async def test_a_task_can_be_revoked_and_revoking_can_be_repeated(
    client: httpx2.AsyncClient, store: Store
) -> None:
    created = (await client.post("/v1/tasks", json=TASK, headers=key(HOST))).json()
    for _ in range(2):
        response = await client.delete(f"/v1/tasks/{created['task_id']}", headers=key(HOST))
        assert (response.status_code, response.content) == (204, b"")
    task = await store.task_by_token(hashlib.sha256(created["token"].encode()).digest())
    assert task is not None
    assert task.revoked


@pytest.mark.parametrize("path", [f"/v1/tasks/{uuid4()}", "/v1/tasks/1", "/v1/nothing"])
async def test_what_does_not_exist_is_404(client: httpx2.AsyncClient, path: str) -> None:
    response = await client.delete(path, headers=key(HOST))
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")


async def test_a_wrong_method_is_405(client: httpx2.AsyncClient) -> None:
    response = await client.get("/v1/tasks", headers=key(HOST))
    assert (response.status_code, response.json()["error"]["code"]) == (405, "method_not_allowed")
    assert response.headers["allow"] == "POST"


@pytest.mark.parametrize(
    "body",
    [b"", b"{", b"[]", b"\xff", json.dumps(TASK | {"admin": "s3cret"}).encode(), b"9" * 300_000],
)
async def test_a_bad_body_is_422_and_is_not_repeated(
    client: httpx2.AsyncClient, body: bytes
) -> None:
    response = await client.post("/v1/tasks", content=body, headers=key(HOST))
    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_request")
    assert "s3cret" not in response.text


async def test_a_database_that_is_down_is_503() -> None:
    store = Store("postgresql://nobody@127.0.0.1:1/nothing", uuid4())
    async with client_for(store) as client:
        response = await client.post("/v1/tasks", json=TASK, headers=key(HOST))
    assert (response.status_code, response.json()["error"]["code"]) == (503, "store_unavailable")
    assert "127.0.0.1" not in response.text


async def test_an_unexpected_error_is_500_without_details(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(**_: object) -> None:
        raise RuntimeError("s3cret")

    monkeypatch.setattr(store, "create_task", broken)
    async with client_for(store) as client:
        response = await client.post("/v1/tasks", json=TASK, headers=key(HOST))
    assert (response.status_code, response.json()["error"]["code"]) == (500, "internal_error")
    assert "s3cret" not in response.text


def test_weak_or_equal_keys_are_refused() -> None:
    with pytest.raises(ValueError, match="host key"):
        Keys(host="short", approver=APPROVER)
    with pytest.raises(ValueError, match="approver key"):
        Keys(host=HOST, approver="")
    with pytest.raises(ValueError, match="must be different"):
        Keys(host=HOST, approver=HOST)


def test_only_a_bearer_header_counts() -> None:
    assert bearer("Bearer abc") == "abc"
    assert bearer("bearer  abc ") == "abc"
    for header in (None, "", "Bearer", "Bearer ", "Basic abc", "abc"):
        assert bearer(header) is None
