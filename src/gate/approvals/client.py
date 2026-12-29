"""The two approval endpoints, as seen by the command-line tool."""

import urllib.error
import urllib.request
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from gate.contracts import (
    Answer,
    ApprovalAnswer,
    ApprovalAnswered,
    ErrorBody,
    HeldCall,
    HeldCallList,
)
from gate.contracts.base import Contract
from gate.display import visible

TIMEOUT_SECONDS = 10


class GateError(Exception):
    """The message is safe to print."""

    def __init__(self, message: str, *, temporary: bool = False, exit_code: int = 1) -> None:
        super().__init__(message)
        self.temporary = temporary
        self.exit_code = exit_code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could send the approver key to another server."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class ApprovalsClient:
    def __init__(self, url: str, key: str) -> None:
        if not url.startswith(("http://", "https://")):
            raise GateError("The address of the gate must start with http:// or https://.")
        self._url = url.rstrip("/")
        self._key = key
        # Without a proxy from the environment, because the request carries the approver key.
        self._opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))

    def held(self) -> HeldCallList:
        return self._send("GET", "/v1/approvals?status=open", None, HeldCallList)

    def find(self, call_id: UUID) -> HeldCall:
        held = self.held()
        for call in held.approvals:
            if call.id == call_id:
                return call
        hint = ""
        if held.total > len(held.approvals):
            hint = f" Only the {len(held.approvals)} most urgent of {held.total} can be shown."
        raise GateError(f"No waiting call has the id {call_id}.{hint}")

    def answer(self, call_id: UUID, answer: Answer) -> ApprovalAnswered:
        body = ApprovalAnswer(answer=answer)
        return self._send("POST", f"/v1/approvals/{call_id}", body, ApprovalAnswered)

    def _send[T: Contract](
        self, method: str, path: str, body: Contract | None, model: type[T]
    ) -> T:
        request = urllib.request.Request(  # noqa: S310
            self._url + path,
            method=method,
            data=body.model_dump_json().encode() if body else None,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                return model.model_validate_json(response.read())
        except urllib.error.HTTPError as error:
            raise _refused(error) from None
        except ValidationError:
            raise GateError("This address does not answer like a gate.") from None
        except OSError as error:
            reason = getattr(error, "reason", None) or error
            text = visible(str(reason), 200)
            raise GateError(f"No answer from the gate: {text}", temporary=True) from None


def _refused(error: urllib.error.HTTPError) -> GateError:
    try:
        text = ErrorBody.model_validate_json(error.read()).error.message
    except (ValidationError, OSError):
        text = f"HTTP status {error.code}, not from a gate"
    return GateError(visible(text, 500), temporary=error.code >= 500)
