"""Rules shared by every message that enters or leaves the gate."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

MAX_TEXT_CHARS = 16_000
MAX_NAME_CHARS = 128


class Contract(BaseModel):
    """Strict and closed: a misspelled or mistyped field is an error, not a silent default."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        # Covers only the printed error. `errors()` still holds the input: for a client or a log,
        # use `gate.contracts.invalid_request`.
        hide_input_in_errors=True,
    )


def _storable_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain NUL characters, which PostgreSQL cannot store")
    if not value.strip():
        raise ValueError("must not be blank")
    return value


type Text = Annotated[
    str, StringConstraints(max_length=MAX_TEXT_CHARS), AfterValidator(_storable_text)
]
# The form the MCP specification recommends for tool names. It leaves no room for look-alikes.
type Name = Annotated[
    str, StringConstraints(max_length=MAX_NAME_CHARS, pattern=r"^[A-Za-z0-9._-]+$")
]
