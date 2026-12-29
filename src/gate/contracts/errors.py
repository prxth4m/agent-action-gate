"""The error body of the HTTP API: {"error": {"code": "...", "message": "..."}}."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from pydantic import ValidationError

from gate.contracts.base import Contract


class ErrorCode(StrEnum):
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    ALREADY_ANSWERED = "already_answered"
    APPROVAL_CLOSED = "approval_closed"
    INVALID_REQUEST = "invalid_request"
    INTERNAL_ERROR = "internal_error"
    STORE_UNAVAILABLE = "store_unavailable"


STATUS_OF: Mapping[ErrorCode, int] = MappingProxyType(
    {
        ErrorCode.UNAUTHORIZED: 401,
        ErrorCode.FORBIDDEN: 403,
        ErrorCode.NOT_FOUND: 404,
        ErrorCode.METHOD_NOT_ALLOWED: 405,
        ErrorCode.ALREADY_ANSWERED: 409,
        ErrorCode.APPROVAL_CLOSED: 410,
        ErrorCode.INVALID_REQUEST: 422,
        ErrorCode.INTERNAL_ERROR: 500,
        ErrorCode.STORE_UNAVAILABLE: 503,
    }
)


class ErrorDetail(Contract):
    code: ErrorCode
    message: str


class ErrorBody(Contract):
    error: ErrorDetail


def invalid_request(error: ValidationError) -> ErrorBody:
    """Say what is wrong with a message without repeating any part of it, not even a key."""
    problems = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        path = item["loc"][:-1] if item["type"] == "extra_forbidden" else item["loc"]
        problems.append(f"{'.'.join(map(str, path)) or 'body'}: {item['msg']}")
    return ErrorBody(error=ErrorDetail(code=ErrorCode.INVALID_REQUEST, message="; ".join(problems)))
