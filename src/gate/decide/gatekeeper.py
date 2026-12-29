"""The decision order of DESIGN.md section 4. Nothing here forwards a call; it says if one may be."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from gate.contracts import VERDICT_OF, ReasonCode, ToolMode, Verdict
from gate.decide.judge import Judge, JudgeInput, Thresholds
from gate.origin import DEFAULT_MASKED_KEYS, find_origins, mask
from gate.store.records import Decision, NewCall, Task
from gate.store.store import Store, StoreUnavailable, TaskClosed
from gate.tracing import span

JUDGE_TIMEOUT_SECONDS = 1.0
HOLD_SECONDS = 120.0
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

    async def decide(
        self,
        token_hash: bytes,
        tool: str,
        describe: Callable[[], Awaitable[str]],
        arguments: dict[str, Any],
    ) -> Outcome:
        """Decide on one call and store the decision. `describe` is asked only for the judge."""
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
        shown, masked = mask(arguments, self._masked_keys)
        call = NewCall(call_id, task.id, tool, shown, masked, ())
        ended = _ended(task)
        if ended is not None:
            return await self._store_block(call, ended)

        mode = task.tools.get(tool)
        if mode is None:
            decision = Decision(ReasonCode.TOOL_NOT_GRANTED, shadow=self.shadow)
        elif mode is ToolMode.AUTO:
            decision = Decision(ReasonCode.RULE_AUTO, shadow=self.shadow)
        else:
            with span("gate.rules"):
                history = await self._store.history(task.id)
                origins = find_origins(arguments, task.request, history)
            call = NewCall(
                call_id,
                task.id,
                tool,
                shown,
                masked,
                tuple(o.model_dump(mode="json") for o in origins),
            )
            if mode is ToolMode.HUMAN:
                decision = Decision(ReasonCode.RULE_HUMAN, shadow=self.shadow)
            else:
                decision = await self._ask_judge(
                    describe,
                    lambda description: JudgeInput(
                        task.request, task.policy, tool, description, arguments, history, origins
                    ),
                )
        try:
            with span("gate.store.write"):
                deadline = await self._store.record_decision(
                    call, decision, hold_seconds=self._hold_seconds
                )
        except TaskClosed as closed:
            return await self._store_block(call, closed.reason)
        forward = self.shadow or VERDICT_OF[decision.reason] is Verdict.ALLOW
        return Outcome(call_id, task.id, decision, forward, deadline)

    async def _store_block(self, call: NewCall, reason: ReasonCode) -> Outcome:
        """The task has ended. That is not a judgement, so shadow mode does not lift it."""
        decision = Decision(reason)
        await self._store.record_decision(call, decision, hold_seconds=0)
        return Outcome(call.id, call.task_id, decision, forward=False)

    async def _ask_judge(
        self, describe: Callable[[], Awaitable[str]], call: Callable[[str], JudgeInput]
    ) -> Decision:
        if self._judge is None or self._thresholds is None:
            return Decision(ReasonCode.JUDGE_UNAVAILABLE, shadow=self.shadow)
        try:
            with span("gate.judge"):
                async with asyncio.timeout(JUDGE_TIMEOUT_SECONDS):
                    score = await self._judge.score(call(await describe()))
        except Exception as error:  # noqa: BLE001
            # Whatever goes wrong in a model, a person decides instead. Only the type is logged,
            # because the message may quote the arguments.
            logger.warning("judge unavailable: %s", type(error).__name__)
            return Decision(ReasonCode.JUDGE_UNAVAILABLE, shadow=self.shadow)
        reason = self._thresholds.reason(score.value)
        if reason is ReasonCode.JUDGE_UNAVAILABLE:
            return Decision(reason, model_version=score.model_version, shadow=self.shadow)
        return Decision(reason, score.value, score.model_version, self.shadow)


def _ended(task: Task) -> ReasonCode | None:
    if task.revoked:
        return ReasonCode.TASK_REVOKED
    return ReasonCode.TASK_EXPIRED if task.expired else None


def _not_stored(call_id: UUID, task_id: UUID | None, reason: ReasonCode) -> Outcome:
    return Outcome(call_id, task_id, Decision(reason), forward=False)
