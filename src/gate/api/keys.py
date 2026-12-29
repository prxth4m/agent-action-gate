"""Who may call what: one key for the host app, one for the approver, one token per task."""

import hashlib
import hmac
import secrets
from enum import Enum
from pathlib import Path

MIN_KEY_CHARS = 32
TASK_PREFIX = "gate_task_"  # lets a secret scanner recognise a leaked token


class Role(Enum):
    HOST = "host"
    APPROVER = "approver"


class Keys:
    """Holds only hashes, so a key cannot leak through a log or a traceback."""

    def __init__(self, *, host: str, approver: str) -> None:
        for name, key in (("host", host), ("approver", approver)):
            if len(key) < MIN_KEY_CHARS:
                raise ValueError(f"the {name} key must have at least {MIN_KEY_CHARS} characters")
        if host == approver:
            # Otherwise whoever registers tasks could also approve their calls.
            raise ValueError("the host key and the approver key must be different")
        self._hashes = {Role.HOST: hash_token(host), Role.APPROVER: hash_token(approver)}

    def role_of(self, credential: str) -> Role | None:
        offered = hash_token(credential)
        matches = [
            role for role, known in self._hashes.items() if hmac.compare_digest(known, offered)
        ]
        return matches[0] if matches else None


def hash_token(token: str) -> bytes:
    # The tokens are long and random, so a slow password hash would add nothing.
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).digest()


def new_task_token() -> str:
    return TASK_PREFIX + secrets.token_urlsafe(32)


def read_key(path: Path) -> str:
    return path.read_text("utf-8").strip()


def bearer(header: str | None) -> str | None:
    """The credential of an `Authorization: Bearer ...` header."""
    scheme, _, credential = (header or "").partition(" ")
    return credential.strip() or None if scheme.lower() == "bearer" else None
