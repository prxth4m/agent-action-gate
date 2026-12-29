import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import gate.tracing
from gate.tracing import span


@pytest.fixture
def exporter(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(gate.tracing, "_tracer", provider.get_tracer("test"))
    return exporter


def test_an_error_is_marked_without_its_message(exporter: InMemorySpanExporter) -> None:
    with pytest.raises(ValueError, match="SECRET"), span("work"):
        raise ValueError("SECRET argument")
    [finished] = exporter.get_finished_spans()
    assert finished.status.description == "ValueError"
    assert "SECRET" not in finished.to_json()


def test_a_call_starts_its_own_trace(exporter: InMemorySpanExporter) -> None:
    with span("of the agent"), span("gate.call", root=True), span("inside"):
        pass
    inside, call, outer = exporter.get_finished_spans()
    assert inside.context and call.context and outer.context
    assert inside.context.trace_id == call.context.trace_id != outer.context.trace_id
    assert call.parent is None
