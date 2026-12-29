"""Hide the values of secret-looking arguments before they are stored or shown."""

from collections.abc import Collection
from typing import Any

from gate.origin.pointer import child

MASK = "[masked]"
DEFAULT_MASKED_KEYS = frozenset(
    {"password", "passwd", "passphrase", "secret", "clientsecret", "token", "accesstoken"}
    | {"refreshtoken", "apikey", "accesskey", "privatekey", "authorization", "credentials"}
)


def plain_key(name: str) -> str:
    """One form for api_key, api-key and apiKey."""
    return "".join(char for char in name.casefold() if char.isalnum())


def mask(
    arguments: dict[str, Any], keys: Collection[str]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """A copy with the values of the given keys hidden at any depth, and JSON Pointers to them."""
    masked: list[str] = []

    def copy(value: Any, path: str) -> Any:
        if isinstance(value, dict):
            result = {}
            for name, item in value.items():
                here = child(path, name)
                if plain_key(name) in keys:
                    masked.append(here)
                    result[name] = MASK
                else:
                    result[name] = copy(item, here)
            return result
        if isinstance(value, list):
            return [copy(item, child(path, index)) for index, item in enumerate(value)]
        return value

    return copy(arguments, ""), tuple(masked)
