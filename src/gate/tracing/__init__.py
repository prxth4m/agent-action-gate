"""One trace per tool call. Spans hold ids, verdicts, reasons and times, never argument values."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Span, Status, StatusCode

_tracer = trace.get_tracer("gate")


@contextmanager
def span(name: str, *, root: bool = False, **attributes: str | float | bool) -> Iterator[Span]:
    """A span around a block. An error sets its type only, because messages may quote arguments.

    `root` starts a new trace, whatever trace the agent claims to be part of.
    """
    with _tracer.start_as_current_span(
        name,
        context=Context() if root else None,
        attributes={f"gate.{key}": value for key, value in attributes.items()},
        record_exception=False,
        set_status_on_exception=False,
    ) as current:
        try:
            yield current
        except BaseException as error:
            current.set_status(Status(StatusCode.ERROR, type(error).__name__))
            raise


def configure() -> None:
    """Send traces to a collector if OTEL_EXPORTER_OTLP_ENDPOINT is set. Otherwise do nothing."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "agent-action-gate"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
