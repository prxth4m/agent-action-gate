"""Numbers for Prometheus. No label holds anything an agent can choose, so there are few series."""

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from gate.approvals.waiting import Waiting
from gate.contracts import VERDICT_OF, ReasonCode
from gate.decide import Outcome
from gate.model.judge import ModelJudge
from gate.store.store import Store

_BUCKETS = (0.002, 0.005, 0.01, 0.015, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1, 2)
# Two heartbeats may fail before a gate counts as ill.
MAX_SILENCE_SECONDS = 5.0


class Metrics:
    def __init__(self, store: Store, waiting: Waiting, model: ModelJudge | None = None) -> None:
        self._store = store
        self._model = model
        # A registry of its own, so that two gates in one process do not get mixed up.
        self._registry = registry = CollectorRegistry()
        self._decisions = Counter(
            "gate_decisions",
            "Decisions on tool calls. In shadow mode nothing but an ended task stops a call.",
            ["verdict", "reason", "shadow"],
            registry=registry,
        )
        self._answers = Counter(
            "gate_answers",
            "How held calls that waited at this gate ended.",
            ["verdict", "reason"],
            registry=registry,
        )
        self._seconds = Histogram(
            "gate_decision_seconds",
            "Time to decide on a call and store the decision, without waiting for a person.",
            buckets=_BUCKETS,
            registry=registry,
        )
        Gauge(
            "gate_waiting_calls", "Held calls that wait at this gate now.", registry=registry
        ).set_function(lambda: waiting.count)
        Gauge(
            "gate_store_errors",
            "Database operations that failed or took over a second, since the start.",
            registry=registry,
        ).set_function(lambda: store.errors)
        Gauge(
            "gate_model_ready",
            "1 if the model can score calls. If not, calls in mode judge wait for a person.",
            registry=registry,
        ).set_function(lambda: float(model is not None and model.ready))

    def decided(self, outcome: Outcome, seconds: float) -> None:
        decision = outcome.decision
        shadow = "true" if decision.shadow else "false"
        self._decisions.labels(outcome.verdict, decision.reason, shadow).inc()
        self._seconds.observe(seconds)

    def answered(self, reason: ReasonCode) -> None:
        self._answers.labels(VERDICT_OF[reason], reason).inc()

    def routes(self) -> list[Route]:
        return [Route("/metrics", self._show), Route("/healthz", self._health)]

    async def _show(self, request: Request) -> Response:
        return Response(
            generate_latest(self._registry), headers={"content-type": CONTENT_TYPE_LATEST}
        )

    async def _health(self, request: Request) -> Response:
        # From the last heartbeat, so that asking often does not add load to the database.
        healthy = self._store.silence() < MAX_SILENCE_SECONDS
        model = "off" if self._model is None else "ok" if self._model.ready else "unavailable"
        return JSONResponse(
            {
                "status": "ok" if healthy else "error",
                "store": "ok" if healthy else "unavailable",
                # Not an error of the gate: without the model, a person decides.
                "model": model,
            },
            200 if healthy else 503,
        )
