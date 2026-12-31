"""Checks task tokens for the MCP endpoint, and how many requests each of them has open."""

import asyncio
from collections import Counter, OrderedDict

from fastmcp.server.auth import AccessToken, TokenVerifier
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from gate.api.keys import TASK_PREFIX, hash_token
from gate.store.store import Store, StoreUnavailable

MAX_OPEN = 100
"""Requests with one token at the same time. Twenty of them can wait for a person."""
MAX_OPEN_TOTAL = 800
"""Of all agents together. The rest of the connections is for approvers and health checks."""
MAX_ASKING = 5
MAX_KNOWN = 10_000


class TaskTokenVerifier(TokenVerifier):
    """Lets in every token that belongs to a task, also an ended one.

    An agent with an ended task then gets a clear reason for each call instead of a bare 401. The
    decision itself is made per call, from the database.
    """

    def __init__(self, store: Store) -> None:
        super().__init__()
        self._store = store
        # Tokens of tasks never change their task. Without asking again, calls of running tasks do
        # not stand in one line with those who try out tokens.
        self._known: OrderedDict[bytes, str] = OrderedDict()
        self._asking = asyncio.Semaphore(MAX_ASKING)

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith(TASK_PREFIX):
            return None
        token_hash = hash_token(token)
        if (task_id := self._known.get(token_hash)) is not None:
            return AccessToken(token=token, client_id=task_id, scopes=[])
        try:
            async with self._asking:
                task = await self._store.task_by_token(token_hash)
        except StoreUnavailable:
            # The gatekeeper will find the same and block the call with `store_unavailable`.
            return AccessToken(token=token, client_id="unchecked", scopes=[])
        if task is None:
            return None
        self._known[token_hash] = str(task.id)
        if len(self._known) > MAX_KNOWN:
            self._known.popitem(last=False)
        return AccessToken(token=token, client_id=str(task.id), scopes=[])


class RequestLimit:
    """Refuses more than a certain number of requests with the same token at the same time.

    It stands in front of everything else, so a refused request costs no memory and no database.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self._open: Counter[bytes] = Counter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self._app(scope, receive, send)
        header = Headers(scope=scope).get("authorization", "")
        # As the MCP library reads it: "Bearer" in any letter case. All others share one count.
        key = hash_token(header[7:]) if header[:7].lower() == "bearer " else b""
        if self._open[key] >= MAX_OPEN or self._open.total() >= MAX_OPEN_TOTAL:
            refusal = Response("Too many requests at the same time.", 429, {"retry-after": "1"})
            return await refusal(scope, receive, send)
        self._open[key] += 1
        try:
            await self._app(scope, receive, send)
        finally:
            self._open[key] -= 1
            if not self._open[key]:
                del self._open[key]
