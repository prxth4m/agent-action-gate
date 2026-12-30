"""AC-21: the traces that a collector receives over the network."""

import asyncio
import gzip
from collections import defaultdict

import pytest
from fastmcp.exceptions import ToolError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import TracerProvider
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from demo.local import serve
from gate.contracts import ReasonCode
from gate.decide import JudgeInput, Score, Thresholds
from gate.store.store import Store
from gate.tracing import configure
from tests.unit.servers import ToolServer, agent, gate_for, new_task

pytestmark = pytest.mark.anyio
VALUES = ("PRIVATE-VALUE", "771234")


class Calm:
    async def score(self, call: JudgeInput) -> Score:
        return Score(0.01, "stand-in", whole=True)


async def test_ac21(database: str, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[bytes] = []

    async def collect(request: Request) -> Response:
        body = await request.body()
        if request.headers.get("content-encoding") == "gzip":
            body = gzip.decompress(body)
        received.append(body)
        return Response(media_type="application/x-protobuf")

    tools = ToolServer()
    judge = {"judge": Calm(), "thresholds": Thresholds(allow=0.2, block=0.8)}
    collector = Starlette(routes=[Route("/v1/traces", collect, methods=["POST"])])
    async with serve(collector) as address:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", address)
        # The provider is global and can be set once per process. The other tests need it unset.
        providers: list[TracerProvider] = []
        monkeypatch.setattr("gate.tracing.trace.set_tracer_provider", providers.append)
        configure()
        (provider,) = providers
        monkeypatch.setattr("gate.tracing._tracer", provider.get_tracer("gate"))
        async with gate_for(tools, database, **judge) as gate:
            _, token = await new_task(gate, {"note": "judge", "pay": "human"})
            async with agent(gate, token) as client:
                await client.call_tool("note", {"number": 771234})
                with pytest.raises(ToolError):
                    await client.call_tool("other", {"to": "PRIVATE-VALUE"})
                calling = asyncio.create_task(client.call_tool("pay", {"to": "PRIVATE-VALUE"}))
                async with asyncio.timeout(5):
                    while not (held := (await store.held_calls(1))[0]):
                        await asyncio.sleep(0.02)
                await store.answer(held[0].call_id, ReasonCode.APPROVAL_GRANTED)
                await calling
        await asyncio.to_thread(provider.shutdown)

    spans: dict[bytes, set[str]] = defaultdict(set)
    reasons: dict[bytes, str] = {}
    for body in received:
        assert not any(private.encode() in body for private in (*VALUES, token))
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans:
            for scope in resource.scope_spans:
                for span in scope.spans:
                    spans[span.trace_id].add(span.name)
                    for attribute in span.attributes:
                        if span.name == "gate.call" and attribute.key == "gate.reason":
                            reasons[span.trace_id] = attribute.value.string_value
    every = {"gate.call", "gate.rules", "gate.store.read", "gate.store.write"}
    assert {reasons[trace_id]: names for trace_id, names in spans.items()} == {
        "judge_allow": every | {"gate.origins", "gate.judge", "gate.forward"},
        "tool_not_granted": every,
        "rule_human": every | {"gate.origins", "gate.wait", "gate.forward"},
    }
