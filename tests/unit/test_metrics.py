from pathlib import Path

import httpx2
import psycopg
import pytest
from fastmcp.exceptions import ToolError

from demo.local import serve
from gate.proxy.app import build_app
from gate.store.store import Store
from scripts.make_keys import make
from tests.unit.servers import HOST_KEY, ToolServer, agent, gate_for, gate_settings

pytestmark = pytest.mark.anyio


async def read(address: str, path: str) -> httpx2.Response:
    async with httpx2.AsyncClient() as http:
        return await http.get(address + path)


async def test_decisions_are_counted_without_names_an_agent_chose(database: str) -> None:
    task = {
        "request": "Pay",
        "tools": [{"name": "read_inbox", "mode": "auto"}, {"name": "pay", "mode": "human"}],
        "ttl_seconds": 60,
    }
    async with gate_for(ToolServer(), database, hold_seconds=0.3) as gate:
        async with httpx2.AsyncClient() as http:
            answer = await http.post(
                f"{gate}/v1/tasks", json=task, headers={"Authorization": f"Bearer {HOST_KEY}"}
            )
        async with agent(gate, answer.json()["token"]) as client:
            await client.call_tool("read_inbox")
            with pytest.raises(ToolError):
                await client.call_tool("chosen_by_the_agent")
            with pytest.raises(ToolError):
                await client.call_tool("pay", {"to": "x", "amount": 1})
        shown = (await read(gate, "/metrics")).text
    for line in (
        'gate_decisions_total{reason="rule_auto",shadow="false",verdict="allow"} 1.0',
        'gate_decisions_total{reason="tool_not_granted",shadow="false",verdict="block"} 1.0',
        'gate_decisions_total{reason="rule_human",shadow="false",verdict="hold"} 1.0',
        'gate_answers_total{reason="approval_timeout",verdict="block"} 1.0',
        "gate_decision_seconds_count 3.0",
        "gate_waiting_calls 0.0",
        "gate_store_errors 0.0",
        "gate_model_ready 0.0",
    ):
        assert line in shown.splitlines()
    assert "chosen_by_the_agent" not in shown


async def test_health_follows_the_database(database: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async with serve(build_app(gate_settings(database, "http://127.0.0.1:9"))) as gate:
        healthy = await read(gate, "/healthz")
        assert (healthy.status_code, healthy.json()) == (
            200,
            {"status": "ok", "store": "ok", "model": "off"},
        )
        monkeypatch.setattr("gate.metrics.MAX_SILENCE_SECONDS", 0.0)
        ill = await read(gate, "/healthz")
        assert (ill.status_code, ill.json()["store"]) == (503, "unavailable")


async def test_a_gate_without_a_database_is_ill_and_counts_errors() -> None:
    settings = gate_settings("postgresql://nobody@127.0.0.1:9/none", "http://127.0.0.1:9")
    async with serve(build_app(settings)) as gate:
        assert (await read(gate, "/healthz")).status_code == 503
        shown = (await read(gate, "/metrics")).text
    errors = [line for line in shown.splitlines() if line.startswith("gate_store_errors ")]
    assert float(errors[0].split()[1]) >= 1


async def test_a_failing_heartbeat_does_not_count_as_a_sign_of_life(
    store: Store, database: str
) -> None:
    before = store.silence()
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("ALTER TABLE approvals RENAME TO approvals_away")
    with pytest.raises(Exception, match="approvals"):
        await store.heartbeat()
    assert store.silence() > before


def test_keys_are_private_and_made_only_once(tmp_path: Path) -> None:
    folder = tmp_path / "keys"
    assert set(make(folder)) == {
        "host-key",
        "approver-key",
        "upstream-key",
        "db-password",
        "pgpass",
    }
    assert {path.stat().st_mode & 0o777 for path in folder.iterdir()} == {0o600}
    password = (folder / "db-password").read_text().strip()
    assert (folder / "pgpass").read_text().strip().endswith(f":{password}")
    host = (folder / "host-key").read_text()
    (folder / "pgpass").unlink()
    assert make(folder) == ["pgpass"]
    assert (folder / "host-key").read_text() == host
    assert (folder / "pgpass").read_text().strip().endswith(f":{password}")
