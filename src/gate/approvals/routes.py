"""GET /v1/approvals, GET and POST /v1/approvals/{id}, for the approver."""

import math
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from gate.api.http import ApiError, answer, read, require
from gate.api.keys import Keys, Role
from gate.api.tasks import path_id
from gate.contracts import (
    MAX_LISTED,
    Answer,
    ApprovalAnswer,
    ApprovalAnswered,
    ErrorCode,
    HeldCall,
    HeldCallList,
    ReasonCode,
)
from gate.store.records import HeldRow
from gate.store.store import Store

REASON_OF = {
    Answer.APPROVE: ReasonCode.APPROVAL_GRANTED,
    Answer.DENY: ReasonCode.APPROVAL_DENIED,
}


def approval_routes(store: Store, keys: Keys) -> list[Route]:
    async def held(request: Request) -> Response:
        require(request, keys, Role.APPROVER)
        if request.query_params.get("status", "open") != "open":
            raise ApiError(ErrorCode.INVALID_REQUEST, "Only status=open can be listed.")
        rows, total = await store.held_calls(MAX_LISTED)
        return answer(HeldCallList(approvals=tuple(map(_held_call, rows)), total=total))

    async def show(request: Request) -> Response:
        require(request, keys, Role.APPROVER)
        row = await store.held_call(path_id(request))
        if row is None:
            raise ApiError(ErrorCode.NOT_FOUND, "No waiting call has this id.")
        return answer(_held_call(row))

    async def give_answer(request: Request) -> Response:
        require(request, keys, Role.APPROVER)
        call_id = path_id(request)
        wanted = (await read(request, ApprovalAnswer)).answer
        result = await store.answer(call_id, REASON_OF[wanted])
        if result is None:
            raise ApiError(ErrorCode.NOT_FOUND, "There is no such held call.")
        final, _ = result
        if final.reason is REASON_OF[wanted]:
            return answer(
                ApprovalAnswered(id=call_id, answer=wanted, answered_at=final.answered_at)
            )
        if final.reason in REASON_OF.values():
            raise ApiError(ErrorCode.ALREADY_ANSWERED, f"The answer was already: {final.reason}.")
        raise ApiError(
            ErrorCode.APPROVAL_CLOSED, f"Too late, the call was blocked: {final.reason}."
        )

    return [
        Route("/v1/approvals", held, methods=["GET"]),
        Route("/v1/approvals/{id}", show, methods=["GET"]),
        Route("/v1/approvals/{id}", give_answer, methods=["POST"]),
    ]


def _held_call(row: HeldRow) -> HeldCall:
    # Built from JSON, so that every origin gets its own type back.
    return HeldCall.model_validate(
        {
            "id": row.call_id,
            "task_id": row.task_id,
            "request": row.request,
            "policy": row.policy,
            "tool": _sendable(row.tool),
            "arguments": _sendable(row.arguments),
            "masked": _sendable(list(row.masked)),
            "reason": row.reason,
            "deadline": row.deadline,
            "origins": _sendable(list(row.origins)),
        },
        strict=False,
    )


def _sendable(value: Any) -> Any:
    """Replace what the answer cannot carry. One such value must not make the whole list fail.

    JSON has no NaN and no infinity: they would arrive as null, which is not what is sent. Half of
    a character pair cannot be encoded at all.
    """
    if isinstance(value, dict):
        return {_sendable(name): _sendable(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_sendable(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return f"{value} (not a finite number)"
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    return value
