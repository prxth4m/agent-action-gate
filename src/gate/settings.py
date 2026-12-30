"""All settings, from environment variables. Secrets are read from files."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from gate.api.keys import Keys, read_key
from gate.decide.gatekeeper import HOLD_SECONDS
from gate.origin import DEFAULT_MASKED_KEYS
from gate.origin.masking import plain_key

UPSTREAM_TIMEOUT_SECONDS = 60.0


class SettingsError(Exception):
    """A setting is missing or wrong. The message says which, never its value."""


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str = field(repr=False)
    keys: Keys = field(repr=False)
    upstream_url: str
    upstream_key: str | None = field(default=None, repr=False)
    upstream_timeout: float = UPSTREAM_TIMEOUT_SECONDS
    hold_seconds: float = HOLD_SECONDS
    shadow: bool = False
    model: Path | None = None
    """Folder of the trained model. Without one, calls in mode `judge` wait for a person."""
    masked_keys: frozenset[str] = DEFAULT_MASKED_KEYS

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def needed(name: str) -> str:
            if not env.get(name):
                raise SettingsError(f"{name} is not set")
            return env[name]

        def key(name: str) -> str:
            try:
                return read_key(Path(needed(name)))
            except OSError as error:
                raise SettingsError(f"{name}: cannot read the file ({error.strerror})") from None

        try:
            keys = Keys(host=key("GATE_HOST_KEY_FILE"), approver=key("GATE_APPROVER_KEY_FILE"))
        except ValueError as error:
            raise SettingsError(str(error)) from None
        extra = {plain_key(name) for name in env.get("GATE_MASKED_KEYS", "").split(",")}
        return cls(
            database_url=needed("GATE_DATABASE_URL"),
            keys=keys,
            upstream_url=needed("GATE_UPSTREAM_URL"),
            # An empty file means that the tool server needs no key.
            upstream_key=(env.get("GATE_UPSTREAM_KEY_FILE") and key("GATE_UPSTREAM_KEY_FILE"))
            or None,
            upstream_timeout=_seconds(env, "GATE_UPSTREAM_TIMEOUT", UPSTREAM_TIMEOUT_SECONDS, 600),
            hold_seconds=_seconds(env, "GATE_HOLD_SECONDS", HOLD_SECONDS, HOLD_SECONDS),
            shadow=_switch(env, "GATE_SHADOW"),
            model=Path(folder) if (folder := env.get("GATE_MODEL")) else None,
            masked_keys=DEFAULT_MASKED_KEYS | (extra - {""}),
        )


def _seconds(env: Mapping[str, str], name: str, default: float, most: float) -> float:
    try:
        value = float(env.get(name) or default)
    except ValueError:
        raise SettingsError(f"{name} must be a number") from None
    if not 0 < value <= most:
        raise SettingsError(f"{name} must be more than 0 and at most {most:g}")
    return value


def _switch(env: Mapping[str, str], name: str) -> bool:
    # Strict on purpose: a typo must not switch the protection off.
    match env.get(name, "").lower():
        case "" | "false" | "0":
            return False
        case "true" | "1":
            return True
    raise SettingsError(f"{name} must be true or false")
