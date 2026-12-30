"""Puts the parts of a gate together into one web application."""

import asyncio
import logging
import ssl
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager, nullcontext, suppress
from typing import Any
from uuid import uuid4

import fastmcp
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import ProxyClient
from starlette.applications import Starlette
from starlette.routing import Mount

from gate.api.http import EXCEPTION_HANDLERS
from gate.api.tasks import task_routes
from gate.approvals.routes import approval_routes
from gate.approvals.waiting import Waiting
from gate.decide import Gatekeeper, Judge, Thresholds
from gate.metrics import Metrics
from gate.model.judge import ModelJudge
from gate.proxy.auth import RequestLimit, TaskTokenVerifier
from gate.proxy.middleware import GateMiddleware
from gate.settings import Settings
from gate.store.store import Store, StoreUnavailable

HEARTBEAT_SECONDS = 2.0
MAX_REQUEST_BYTES = 1024 * 1024
logger = logging.getLogger("gate")


def build_app(
    settings: Settings, *, judge: Judge | None = None, thresholds: Thresholds | None = None
) -> Starlette:
    # FastMCP's own spans could quote error messages; the gate records its own instead.
    fastmcp.settings.telemetry_mode = "propagation_only"

    model = None
    if judge is None and settings.model is not None:
        judge = model = ModelJudge(settings.model)
        thresholds = model.thresholds
    store = Store(settings.database_url, uuid4())
    waiting = Waiting(store)
    gatekeeper = Gatekeeper(
        store,
        judge=judge,
        thresholds=thresholds,
        shadow=settings.shadow,
        hold_seconds=settings.hold_seconds,
        masked_keys=settings.masked_keys,
    )
    metrics = Metrics(store, waiting, model)
    middleware = GateMiddleware(
        store, gatekeeper, waiting, metrics, hold_seconds=settings.hold_seconds
    )
    proxy = create_proxy(
        _upstream(settings),
        name="agent-action-gate",
        # An unexpected error must not tell an agent about the inside of the network.
        mask_error_details=True,
    )
    proxy.add_middleware(middleware)
    mcp_app = proxy.http_app(
        path="/mcp",
        stateless_http=True,
        # Streamed answers: this is how the gate notices that an agent has hung up (A-6).
        json_response=False,
        max_request_body_size=MAX_REQUEST_BYTES,
        auth=TaskTokenVerifier(store),
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        with suppress(StoreUnavailable):
            await store.heartbeat()
        try:
            async with (
                mcp_app.router.lifespan_context(mcp_app),
                _running(_beat(store), waiting.listen()),
                model or nullcontext(),
            ):
                yield
        finally:
            await middleware.drain()
            await store.close()

    return Starlette(
        routes=[
            *task_routes(store, settings.keys),
            *approval_routes(store, settings.keys),
            *metrics.routes(),
            Mount("/", RequestLimit(mcp_app)),
        ],
        exception_handlers=EXCEPTION_HANDLERS,
        lifespan=lifespan,
    )


def _upstream(settings: Settings) -> ProxyClient[StreamableHttpTransport]:
    # The tool server gets the gate's own credential and nothing from the agent's connection. The
    # agent also cannot be asked for input during a call, since nobody would check its answer.
    return ProxyClient(
        StreamableHttpTransport(
            settings.upstream_url,
            auth=settings.upstream_key,
            # Shared, because reading the certificates again for each call takes 4 ms.
            verify=ssl.create_default_context(),
        ),
        forward_incoming_headers=False,
        mode="auto",
        timeout=settings.upstream_timeout,
        roots=None,
        sampling_handler=None,
        elicitation_handler=None,
        # A tool server that asks for input must not get the call a second time.
        input_required_max_rounds=0,
    )


async def _beat(store: Store) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await store.heartbeat()
        except StoreUnavailable as error:
            logger.error("no heartbeat, store unavailable: %s", error)
        except Exception:
            # A fault in one heartbeat must not end the later ones: other gates would take this one
            # for dead, and doubtful calls would stay open.
            logger.exception("no heartbeat")


@asynccontextmanager
async def _running(*work: Coroutine[Any, Any, None]) -> AsyncIterator[None]:
    tasks = [asyncio.create_task(item) for item in work]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
