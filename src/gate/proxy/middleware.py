"""The one place where tool calls are decided, held and forwarded."""

import asyncio
import json
import logging
import time
from collections.abc import Coroutine, Sequence
from contextlib import suppress
from typing import Any
from uuid import UUID

import mcp_types as mt
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.dependencies import get_access_token, get_http_request
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.base import InputRequiredToolResult
from mcp.shared.exceptions import MCPError

from gate.api.keys import hash_token
from gate.approvals.waiting import Waiting
from gate.contracts import VERDICT_OF, ReasonCode, Verdict, tool_error_text
from gate.decide import Gatekeeper, Outcome
from gate.metrics import Metrics
from gate.store.records import ForwardState
from gate.store.store import Store, StoreUnavailable
from gate.tracing import span

decisions = logging.getLogger("gate.decisions")
logger = logging.getLogger("gate.proxy")

# Everything else MCP offers is refused, because the gate decides on tool calls only.
METHODS = frozenset(
    {"initialize", "server/discover", "ping", "tools/list", "tools/call"}
    | {"resources/list", "resources/templates/list", "prompts/list"}
)
# Request metadata that may reach the tool server. Anything else would be a way around the gate,
# because neither the judge nor a person sees it.
META_KEYS = frozenset({"progressToken", "traceparent", "tracestate"})

MESSAGES = {
    ReasonCode.JUDGE_BLOCK: "This call does not fit the task and was not made.",
    ReasonCode.TOOL_NOT_GRANTED: "This task may not use this tool.",
    ReasonCode.CALL_TOO_LARGE: "The arguments are too large or too deeply nested for the gate.",
    ReasonCode.TOO_MANY_CALLS: "This task has too many calls, or too many that wait for a person.",
    ReasonCode.TASK_UNKNOWN: "The task token is not valid.",
    ReasonCode.TASK_EXPIRED: "The task has expired. Its token no longer works.",
    ReasonCode.TASK_REVOKED: "The task was revoked. Its token no longer works.",
    ReasonCode.APPROVAL_DENIED: "A person looked at this call and denied it. Do not repeat it.",
    ReasonCode.APPROVAL_TIMEOUT: "Nobody approved this call in time, so it was not made.",
    ReasonCode.CLIENT_GONE: "The connection was closed while the call was waiting.",
    ReasonCode.STORE_UNAVAILABLE: "The gate cannot record decisions now, so no call is made.",
}

NO_ANSWER = (
    "The tool server gave no answer. The call may still have been carried out,"
    " so check that before you repeat it."
)


class GateMiddleware(Middleware):
    def __init__(
        self,
        store: Store,
        gatekeeper: Gatekeeper,
        waiting: Waiting,
        metrics: Metrics,
        *,
        hold_seconds: float,
    ) -> None:
        self._store = store
        self._gatekeeper = gatekeeper
        self._waiting = waiting
        self._metrics = metrics
        self._hold_seconds = hold_seconds
        self._background: set[asyncio.Task[Any]] = set()

    async def drain(self) -> None:
        """Finish what has to be written after agents have left."""
        while self._background:
            await asyncio.wait(self._background)

    # --- what an agent can see ----------------------------------------------------------------

    async def on_request(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        if context.method not in METHODS:
            raise MCPError(mt.METHOD_NOT_FOUND, "The gate offers tools only.")
        return await call_next(context)

    async def on_list_tools(
        self, context: MiddlewareContext[mt.ListToolsRequest], call_next: CallNext[Any, Any]
    ) -> Sequence[Tool]:
        token_hash = _token_hash()
        try:
            async with self._gatekeeper.turn(token_hash):
                task = await self._store.task_by_token(token_hash)
        except StoreUnavailable:
            raise MCPError(mt.INTERNAL_ERROR, MESSAGES[ReasonCode.STORE_UNAVAILABLE]) from None
        if task is None or task.expired or task.revoked:
            return []
        tools: Sequence[Tool] = await call_next(context)
        if self._gatekeeper.shadow:
            return tools
        return [tool for tool in tools if tool.name in task.tools]

    async def on_list_resources(self, context: Any, call_next: Any) -> list[Any]:
        return []

    async def on_list_resource_templates(self, context: Any, call_next: Any) -> list[Any]:
        return []

    async def on_list_prompts(self, context: Any, call_next: Any) -> list[Any]:
        return []

    # --- a tool call ----------------------------------------------------------------------------

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        tool, arguments = _tool_name(context.message), context.message.arguments or {}
        with span("gate.call", root=True) as current:
            outcome = await self._decide(tool, arguments, context)
            current.set_attributes(
                {
                    "gate.call_id": str(outcome.call_id),
                    "gate.verdict": outcome.verdict,
                    "gate.reason": outcome.decision.reason,
                    "gate.shadow": outcome.decision.shadow,
                }
            )
            if outcome.deadline is not None:
                with span("gate.wait") as waiting:
                    reason = await self._wait(outcome.call_id)
                    waiting.set_attribute("gate.reason", reason)
            elif not outcome.forward:
                reason = outcome.decision.reason
            else:
                return await self._forward(outcome.call_id, context, call_next)
            if VERDICT_OF[reason] is Verdict.ALLOW:
                return await self._forward(outcome.call_id, context, call_next)
            raise ToolError(tool_error_text(reason, MESSAGES[reason]))

    async def _decide(
        self,
        tool: str,
        arguments: dict[str, Any],
        context: MiddlewareContext[mt.CallToolRequestParams],
    ) -> Outcome:
        """Decide in a task of its own: an agent that hangs up must not cut a write in half."""

        async def describe() -> str:
            server = context.fastmcp_context and context.fastmcp_context.fastmcp
            found = await server.get_tool(tool) if server else None
            return (found and found.description) or ""

        async def decide() -> Outcome:
            start = time.perf_counter()
            outcome = await self._gatekeeper.decide(token_hash, tool, describe, arguments)
            seconds = time.perf_counter() - start
            self._metrics.decided(outcome, seconds)
            _log(outcome, tool, seconds)
            return outcome

        token_hash = _token_hash()
        deciding = self._spawn(decide())
        try:
            return await asyncio.shield(deciding)
        except asyncio.CancelledError:

            async def clean_up() -> None:
                outcome = await deciding
                if outcome.forward or outcome.deadline is not None:
                    await self._store.abandon(outcome.call_id)
                if outcome.deadline is not None:
                    self._answered(outcome.call_id, ReasonCode.CLIENT_GONE)

            self._spawn(clean_up())
            raise

    async def _wait(self, call_id: UUID) -> ReasonCode:
        """Wait for a person. `approval_granted` means that this gate has claimed the call."""
        reason = ReasonCode.CLIENT_GONE  # unless something else comes first
        try:
            reason = await self._wait_and_claim(call_id)
            return reason
        except asyncio.CancelledError:
            self._spawn(self._store.abandon(call_id))
            raise
        finally:
            self._answered(call_id, reason)

    async def _wait_and_claim(self, call_id: UUID) -> ReasonCode:
        try:
            reason = await self._waiting.wait(call_id, self._hold_seconds)
            if reason is ReasonCode.APPROVAL_GRANTED:
                if await _client_has_left():
                    reason = ReasonCode.CLIENT_GONE
                elif not await self._store.claim_approved(call_id):
                    return await self._store.why_lost(call_id)
            if reason in (ReasonCode.CLIENT_GONE, ReasonCode.STORE_UNAVAILABLE):
                await self._store.abandon(call_id)
            return reason
        except StoreUnavailable:
            self._spawn(self._store.abandon(call_id))
            return ReasonCode.STORE_UNAVAILABLE

    def _answered(self, call_id: UUID, reason: ReasonCode) -> None:
        self._metrics.answered(reason)
        line = {"event": "answer", "call_id": str(call_id), "reason": reason}
        decisions.info(json.dumps(line))

    async def _forward(
        self,
        call_id: UUID,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Send a call to the tool server. The only caller of `call_next` for tool calls."""
        # Unless the tool server answers, nobody can know whether the call ran.
        state, text, whole = ForwardState.UNKNOWN, None, True
        try:
            with span("gate.forward"):
                _keep_only_known_metadata(context)
                result = await call_next(context)
        except NotFoundError:
            state = ForwardState.NOT_FORWARDED
            raise ToolError("The tool server is not reachable or has no such tool.") from None
        except Exception as error:  # noqa: BLE001
            # FastMCP would tell the agent to try again after a timeout. That could pay twice.
            logger.warning("no answer for call %s: %s", call_id, type(error).__name__)
            raise ToolError(NO_ANSWER) from None
        else:
            if isinstance(result, InputRequiredToolResult):
                state = ForwardState.FAILED
                raise ToolError("The tool asked for more input, which the gate cannot check.")
            state = ForwardState.FAILED if result.is_error else ForwardState.DONE
            text, whole = _text_of(result)
            return result
        finally:
            # Written before the agent gets the result, so that its next call can be judged by it.
            await asyncio.shield(self._spawn(self._report(call_id, state, text, whole)))

    async def _report(
        self, call_id: UUID, state: ForwardState, text: str | None, whole: bool
    ) -> None:
        try:
            await self._store.finish_call(call_id, state, text, whole=whole)
        except StoreUnavailable:
            logger.warning("the end of call %s will be stored later", call_id)
        except Exception as error:  # noqa: BLE001
            # The call has run. An error here must not make the agent believe that it failed.
            logger.error("the end of call %s was not stored: %s", call_id, type(error).__name__)

    def _spawn[T](self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(work)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task


def _token_hash() -> bytes:
    token = get_access_token()
    if token is None:
        raise MCPError(mt.INVALID_REQUEST, "A task token is needed.")
    return hash_token(token.token)


def _tool_name(message: mt.CallToolRequestParams) -> str:
    """The name to decide on. Special forms of a call get a name that no task can be granted.

    An agent may ask for an old version of a tool, or send further input for a call that was
    decided earlier. Neither is part of what the judge or a person would see.
    """
    name = message.name
    fastmcp_meta = (message.meta or {}).get("fastmcp")
    if isinstance(fastmcp_meta, dict) and fastmcp_meta.get("version") is not None:
        name += "@version"
    if message.input_responses is not None or message.request_state is not None:
        name += "+input"
    return name


def _keep_only_known_metadata(context: MiddlewareContext[Any]) -> None:
    request = context.fastmcp_context and context.fastmcp_context.request_context
    meta: Any = request.meta if request else None
    if meta:
        for key in [key for key in meta if key not in META_KEYS]:
            del meta[key]


async def _client_has_left() -> bool:
    try:
        request = get_http_request()
    except RuntimeError:
        return False  # not called over HTTP
    return await request.is_disconnected()


def _text_of(result: ToolResult) -> tuple[str, bool]:
    """All text that the agent gets, and whether there is anything else, such as an image."""
    parts, whole = [], True
    for block in result.content:
        match block:
            case mt.TextContent():
                parts.append(block.text)
            case mt.EmbeddedResource(resource=mt.TextResourceContents() as resource):
                parts.append(f"{resource.uri}\n{resource.text}")
            case mt.ResourceLink():
                said = (block.uri, block.name, block.title, block.description)
                parts.append("\n".join(str(text) for text in said if text))
            case _:
                parts.append(f"[{block.type}]")
                whole = False
    text = "\n".join(parts)
    structured = result.structured_content
    if structured is None or structured == {"result": text}:
        return text, whole
    with suppress(ValueError, RecursionError):  # most tools send the same data twice
        same = json.loads(text)
        if structured in (same, {"result": same}):
            return text, whole
    return "\n".join([*parts, json.dumps(structured, ensure_ascii=False)]), whole


def _log(outcome: Outcome, tool: str, seconds: float) -> None:
    decision = outcome.decision
    line = {
        "event": "decision",
        "call_id": str(outcome.call_id),
        "task_id": outcome.task_id and str(outcome.task_id),
        "tool": tool[:128],
        "verdict": outcome.verdict,
        "reason": decision.reason,
        "score": decision.score,
        "shadow": decision.shadow,
        "ms": round(seconds * 1000, 1),
    }
    decisions.info(json.dumps(line))
