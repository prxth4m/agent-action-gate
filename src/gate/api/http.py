"""What all endpoints share: the key check, reading a body, and errors in the documented shape."""

import logging
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, cast

from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from gate.api.keys import Keys, Role, bearer
from gate.contracts import STATUS_OF, ErrorBody, ErrorCode, ErrorDetail, invalid_request
from gate.contracts.base import Contract
from gate.store.store import StoreUnavailable

MAX_BODY_BYTES = 256 * 1024
logger = logging.getLogger("gate.api")


class ApiError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.body = ErrorBody(error=ErrorDetail(code=code, message=message))


def answer(body: Contract, status: int = 200) -> Response:
    # Tokens and tool arguments must not stay in a cache.
    return Response(
        body.model_dump_json(),
        status,
        {"cache-control": "no-store"},
        media_type="application/json",
    )


def require(request: Request, keys: Keys, role: Role) -> None:
    credential = bearer(request.headers.get("authorization"))
    if credential is None:
        raise ApiError(ErrorCode.UNAUTHORIZED, "Send the key as 'Authorization: Bearer <key>'.")
    found = keys.role_of(credential)
    if found is None:
        raise ApiError(ErrorCode.UNAUTHORIZED, "The key is not valid here.")
    if found is not role:
        raise ApiError(ErrorCode.FORBIDDEN, f"This needs the {role.value} key.")


async def read[T: Contract](request: Request, model: type[T]) -> T:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ApiError(
                ErrorCode.INVALID_REQUEST, f"The body is larger than {MAX_BODY_BYTES} bytes."
            )
    return model.model_validate_json(bytes(body))


def _error(body: ErrorBody) -> Response:
    status = STATUS_OF[body.error.code]
    response = answer(body, status)
    if status == 401:
        response.headers["www-authenticate"] = "Bearer"
    return response


async def _on_api_error(request: Request, error: Exception) -> Response:
    return _error(cast(ApiError, error).body)


async def _on_validation_error(request: Request, error: Exception) -> Response:
    return _error(invalid_request(cast(ValidationError, error)))


async def _on_store_error(request: Request, error: Exception) -> Response:
    logger.error("store unavailable: %s", error)
    message = "The database did not answer. Nothing was confirmed; try again."
    return _error(ApiError(ErrorCode.STORE_UNAVAILABLE, message).body)


async def _on_http_error(request: Request, error: Exception) -> Response:
    error = cast(HTTPException, error)
    code = ErrorCode.METHOD_NOT_ALLOWED if error.status_code == 405 else ErrorCode.NOT_FOUND
    response = _error(ApiError(code, error.detail).body)
    response.headers.update(error.headers or {})
    return response


async def _on_unexpected_error(request: Request, error: Exception) -> Response:
    return _error(ApiError(ErrorCode.INTERNAL_ERROR, "Something went wrong in the gate.").body)


EXCEPTION_HANDLERS: Mapping[Any, Any] = MappingProxyType(
    {
        ApiError: _on_api_error,
        ValidationError: _on_validation_error,
        StoreUnavailable: _on_store_error,
        HTTPException: _on_http_error,
        Exception: _on_unexpected_error,
    }
)
