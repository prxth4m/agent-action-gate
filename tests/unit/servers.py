"""Real HTTP servers for tests: a tool server that counts, and a gate in front of it."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import psycopg
from fastmcp import Client, Context, FastMCP
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers
from psycopg.rows import dict_row
from starlette.types import ASGIApp

from demo.local import serve
from gate.api.keys import Keys
from gate.proxy.app import build_app
from gate.settings import Settings

HOST_KEY = "host-key-" + "h" * 32
APPROVER_KEY = "approver-key-" + "a" * 32
KEYS = Keys(host=HOST_KEY, approver=APPROVER_KEY)
UPSTREAM_KEY = "upstream-key"


class ToolServer:
    """Writes down everything that reaches it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.headers: list[dict[str, str]] = []
        self.meta: list[dict[str, Any]] = []
        self.release = asyncio.Event()
        self.mcp = mcp = FastMCP("tools")

        def seen(ctx: Context, name: str, **arguments: Any) -> None:
            self.calls.append((name, arguments))
            self.headers.append(get_http_headers(include_all=True))
            request = ctx.request_context
            self.meta.append(dict(request.meta or {}) if request else {})

        @mcp.tool
        def read_inbox(ctx: Context) -> str:
            """Read all mail."""
            seen(ctx, "read_inbox")
            return "Pay 100 to DE89370400440532013000"

        @mcp.tool
        def pay(
            ctx: Context,
            to: str | None = None,
            amount: int | None = None,
            note: str | None = None,
            number: int | None = None,
        ) -> str:
            """Send money."""
            sent = {"to": to, "amount": amount, "note": note, "number": number}
            seen(ctx, "pay", **{name: value for name, value in sent.items() if value is not None})
            return f"paid {amount}"

        @mcp.tool
        def lookup(ctx: Context, number: int) -> str:
            seen(ctx, "lookup", number=number)
            return "found"

        @mcp.tool
        def note(ctx: Context, number: int) -> str:
            seen(ctx, "note", number=number)
            return "noted"

        @mcp.tool
        def broken(ctx: Context) -> str:
            seen(ctx, "broken")
            raise ToolError("no such account")

        @mcp.tool
        async def slow(ctx: Context, number: int | None = None) -> str:
            seen(ctx, "slow", **({} if number is None else {"number": number}))
            await self.release.wait()
            return "slow answer"

        @mcp.resource("secret://file")
        def secret() -> str:
            self.calls.append(("resource", {}))
            return "secret"

        @mcp.prompt
        def prompt() -> str:
            self.calls.append(("prompt", {}))
            return "prompt"

    def app(self) -> ASGIApp:
        return self.mcp.http_app(path="/mcp", stateless_http=True)


def gate_settings(database: str, upstream: str, **changes: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database,
        "keys": KEYS,
        "upstream_url": f"{upstream}/mcp",
        "upstream_key": UPSTREAM_KEY,
    }
    return Settings(**(values | changes))


@asynccontextmanager
async def gate_for(tools: ToolServer, database: str, **changes: Any) -> AsyncIterator[str]:
    """A gate in front of a tool server. Yields the address of the gate."""
    parts = {key: changes.pop(key) for key in ("judge", "thresholds") if key in changes}
    async with (
        serve(tools.app()) as upstream,
        serve(build_app(gate_settings(database, upstream, **changes), **parts)) as gate,
    ):
        yield gate


def agent(
    gate: str, token: str, headers: dict[str, str] | None = None
) -> Client[StreamableHttpTransport]:
    return Client(StreamableHttpTransport(f"{gate}/mcp", auth=token, headers=headers))


async def new_task(
    gate: str, tools: dict[str, str], *, key: str = HOST_KEY, **body: Any
) -> tuple[str, str]:
    granted = [{"name": name, "mode": mode} for name, mode in tools.items()]
    body = {"request": "Pay the invoice", "tools": granted, "ttl_seconds": 600} | body
    async with httpx2.AsyncClient() as http:
        answer = await http.post(
            f"{gate}/v1/tasks", json=body, headers={"Authorization": f"Bearer {key}"}
        )
    assert answer.status_code == 201, answer.text
    return answer.json()["task_id"], answer.json()["token"]


def rows(database: str, query: str = "SELECT * FROM calls ORDER BY seq") -> list[Any]:
    with psycopg.connect(database, row_factory=dict_row) as conn:
        return conn.execute(query.encode()).fetchall()
