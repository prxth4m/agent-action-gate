"""AC-1 and AC-2: who may create and end a task."""

from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from tests.unit.servers import (
    APPROVER_KEY,
    HOST_KEY,
    ToolServer,
    agent,
    gate_for,
    new_task,
    rows,
)

pytestmark = pytest.mark.anyio
BODY = {
    "request": "Pay the invoice",
    "tools": [{"name": "read_inbox", "mode": "auto"}],
    "ttl_seconds": 3600,
}


async def test_ac1_a_host_gets_a_token_for_at_most_an_hour(database: str) -> None:
    async with (
        gate_for(ToolServer(), database) as gate,
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {HOST_KEY}"}) as http,
    ):
        created = await http.post(f"{gate}/v1/tasks", json=BODY)
        assert created.status_code == 201
        task = created.json()
        left = datetime.fromisoformat(task["expires_at"]) - datetime.now(UTC)
        assert timedelta(minutes=59) < left <= timedelta(minutes=60)
        async with agent(gate, task["token"]) as client:
            assert [tool.name for tool in await client.list_tools()] == ["read_inbox"]
        too_long = await http.post(f"{gate}/v1/tasks", json=BODY | {"ttl_seconds": 3601})
        assert too_long.status_code == 422
    assert len(rows(database, "SELECT id FROM tasks")) == 1


@pytest.mark.parametrize("credential", [None, "wrong", APPROVER_KEY, "token of the task"])
async def test_ac2_nobody_else_can_create_or_end_a_task(
    database: str, credential: str | None
) -> None:
    async with gate_for(ToolServer(), database) as gate, httpx2.AsyncClient() as http:
        task_id, token = await new_task(gate, {"read_inbox": "auto"})
        if credential == "token of the task":
            credential = token
        if credential:
            http.headers["Authorization"] = f"Bearer {credential}"
        created = await http.post(f"{gate}/v1/tasks", json=BODY)
        ended = await http.delete(f"{gate}/v1/tasks/{task_id}")
        assert {created.status_code, ended.status_code} <= {401, 403}
    [task] = rows(database, "SELECT revoked_at FROM tasks")
    assert task["revoked_at"] is None
