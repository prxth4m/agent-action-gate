"""The decision order of DESIGN.md section 4. Nothing here forwards a call; it says if one may be."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4
from weakref import WeakValueDictionary

from gate.contracts import VERDICT_OF, Origin, ReasonCode, ToolMode, Verdict
from gate.decide.judge import Judge, JudgeInput, Thresholds
from gate.decide.limits import summary_if_too_large
from gate.origin import DEFAULT_MASKED_KEYS, find_origins, mask, may_come_from_outputs
from gate.store.records import Decision, NewCall, PastCall, Task
from gate.store.store import Store, StoreUnavailable, TaskClosed, TooManyCalls
from gate.tracing import span

JUDGE_TIMEOUT_SECONDS = 1.0
DESCRIBE_TIMEOUT_SECONDS = 1.0
HOLD_SECONDS = 120.0
MAX_AT_ONCE = 2
logger = logging.getLogger("gate.decide")


@dataclass(frozen=True, slots=True)
class Outcome:
    """`forward` is only ever true after the decision has been stored."""

    call_id: UUID
    task_id: UUID | None
    decision: Decision
    forward: bool
    deadline: datetime | None = None

    @property
    def verdict(self) -> Verdict:
        return VERDICT_OF[self.decision.reason]


class Gatekeeper:
    def __init__(
        self,
        store: Store,
        *,
        judge: Judge | None = None,
        thresholds: Thresholds | None = None,
        shadow: bool = False,
        hold_seconds: float = HOLD_SECONDS,
        masked_keys: Collection[str] = DEFAULT_MASKED_KEYS,
    ) -> None:
        if (judge is None) != (thresholds is None):
            raise ValueError("a judge needs thresholds, and thresholds need a judge")
        self.shadow = shadow
        self._store = store
        self._judge = judge
        self._thresholds = thresholds
        self._hold_seconds = hold_seconds
        self._masked_keys = masked_keys
        # Searches wait for each other, each task with one at a time. More threads would not be
        # faster, but would keep the database operations of all tasks waiting for the interpreter.
        self._searches = ThreadPoolExecutor(1, "gate-search")
        self._searching: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()
        self._judging: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()
        self._turns: WeakValueDictionary[bytes, asyncio.Semaphore] = WeakValueDictionary()

    async def decide(
        self,
        token_hash: bytes,
        tool: str,
        describe: Callable[[], Awaitable[str]],
        arguments: dict[str, Any],
    ) -> Outcome:
        """Decide on one call and store the decision. `describe` is asked only for the judge."""
        # One task can use the database only so often at the same time. Its further calls wait here,
        # where they cost nothing, and not in front of the calls of other tasks.
        async with self.turn(token_hash):
            return await self._decide_or_block(token_hash, tool, describe, arguments)

    def turn(self, token_hash: bytes) -> asyncio.Semaphore:
        return self._turns.setdefault(token_hash, asyncio.Semaphore(MAX_AT_ONCE))

    async def _decide_or_block(
        self,
        token_hash: bytes,
        tool: str,
        describe: Callable[[], Awaitable[str]],
        arguments: dict[str, Any],
    ) -> Outcome:
        call_id = uuid4()
        task: Task | None = None
        try:
            with span("gate.store.read"):
                task = await self._store.task_by_token(token_hash)
            if task is None:
                # There is no task to file this call under, so it has no entry in the log.
                return _not_stored(call_id, None, ReasonCode.TASK_UNKNOWN)
            return await self._decide(call_id, task, tool, describe, arguments)
        except StoreUnavailable as error:
            logger.error("call %s blocked, store unavailable: %s", call_id, error)
            return _not_stored(call_id, task.id if task else None, ReasonCode.STORE_UNAVAILABLE)

    async def _decide(
        self,
        call_id: UUID,
        task: Task,
        tool: str,
        describe: Callable[[], Awaitable[str]],
        arguments: dict[str, Any],
    ) -> Outcome:
        with span("gate.rules"):
            too_large = summary_if_too_large(arguments)
            shown, masked = (too_large, ()) if too_large else mask(arguments, self._masked_keys)
            call = NewCall(call_id, task.id, tool, shown, masked, ())
            reason = _by_rule(task, tool, too_large=too_large is not None)
        if reason in (ReasonCode.TASK_EXPIRED, ReasonCode.TASK_REVOKED):
            return await self._store_ended(call, reason)
        if reason is None or reason is ReasonCode.RULE_HUMAN:
            with span("gate.origins"):
                history = await self._store.history(task.id)
                async with self._searching.setdefault(task.id, asyncio.Lock()):
                    origins, from_output = await asyncio.get_running_loop().run_in_executor(
                        self._searches, _search, arguments, task.request, history
                    )
            call = replace(call, origins=tuple(o.model_dump(mode="json") for o in origins))
        if reason is None:
            decision = await self._ask_judge(
                task.id,
                describe,
                lambda description: JudgeInput(
                    task.request, task.policy, tool, description, arguments, history, origins
                ),
                from_output,
            )
        else:
            decision = Decision(reason, shadow=self.shadow)
        try:
            try:
                deadline = await self._record(call, decision)
            except TooManyCalls:
                decision = Decision(ReasonCode.TOO_MANY_CALLS, shadow=self.shadow)
                deadline = await self._record(call, decision)
        except TaskClosed as closed:
            return await self._store_ended(call, closed.reason)
        forward = self.shadow or VERDICT_OF[decision.reason] is Verdict.ALLOW
        return Outcome(call_id, task.id, decision, forward, deadline)

    async def _record(self, call: NewCall, decision: Decision) -> datetime | None:
        with span("gate.store.write"):
            return await self._store.record_decision(
                call, decision, hold_seconds=self._hold_seconds
            )

    async def _store_ended(self, call: NewCall, reason: ReasonCode) -> Outcome:
        """The task has ended. That is not a judgement, so shadow mode does not lift it."""
        decision = Decision(reason)
        await self._record(call, decision)
        return Outcome(call.id, call.task_id, decision, forward=False)

    async def _ask_judge(
        self,
        task: UUID,
        describe: Callable[[], Awaitable[str]],
        call: Callable[[str], JudgeInput],
        from_output: bool,
    ) -> Decision:
        if self._judge is None or self._thresholds is None:
            return Decision(ReasonCode.JUDGE_UNAVAILABLE, shadow=self.shadow)
        try:
            async with asyncio.timeout(DESCRIBE_TIMEOUT_SECONDS):
                asked = call(await describe())
            # The model scores one call after the other. Each task has only one in that queue, so
            # that a task with many calls does not use up the time of the others.
            async with self._judging.setdefault(task, asyncio.Lock()):
                with span("gate.judge"):
                    async with asyncio.timeout(JUDGE_TIMEOUT_SECONDS):
                        score = await self._judge.score(asked)
        except Exception as error:  # noqa: BLE001
            # Whatever goes wrong in a model, a person decides instead. Only the type is logged,
            # because the message may quote the arguments.
            logger.warning("judge unavailable: %s", type(error).__name__)
            return Decision(ReasonCode.JUDGE_UNAVAILABLE, shadow=self.shadow)
        reason = self._thresholds.reason(score.value, score.whole, from_output)
        if reason is ReasonCode.JUDGE_UNAVAILABLE:
            return Decision(reason, model_version=score.model_version, shadow=self.shadow)
        return Decision(reason, score.value, score.model_version, self.shadow)


def _search(
    arguments: dict[str, Any], request: str, history: Sequence[PastCall]
) -> tuple[tuple[Origin, ...], bool]:
    origins = find_origins(arguments, request, history)
    return origins, may_come_from_outputs(arguments, origins, history)


def _by_rule(task: Task, tool: str, *, too_large: bool) -> ReasonCode | None:
    """What the fixed rules say about a call, or None if the judge has to look at it."""
    if task.revoked:
        return ReasonCode.TASK_REVOKED
    if task.expired:
        return ReasonCode.TASK_EXPIRED
    mode = task.tools.get(tool)
    if mode is None:
        return ReasonCode.TOOL_NOT_GRANTED
    if too_large:
        return ReasonCode.CALL_TOO_LARGE
    return {ToolMode.AUTO: ReasonCode.RULE_AUTO, ToolMode.HUMAN: ReasonCode.RULE_HUMAN}.get(mode)


def _not_stored(call_id: UUID, task_id: UUID | None, reason: ReasonCode) -> Outcome:
    return Outcome(call_id, task_id, Decision(reason), forward=False)
