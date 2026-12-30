"""The hash chain of the log (ADR-0006).

Each entry holds the hash of the entry before it, and `content_hash` covers what the entry is about.
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

GENESIS = bytes(32)


def canonical_json(value: Any) -> str:
    """One text per value: sorted keys, no spaces, ASCII only."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: Any) -> bytes:
    return hashlib.sha256(canonical_json(value).encode("ascii")).digest()


def _time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def decision_content(
    *,
    task_id: str,
    request: str,
    policy: str | None,
    tools_json: str,
    call_seq: int,
    tool: str,
    args_json: str,
    masked_json: str,
    origins_json: str,
    expires_at: datetime,
) -> bytes:
    return _digest(
        ["decision", task_id, request, policy, tools_json]
        + [call_seq, tool, args_json, masked_json, origins_json, _time(expires_at)]
    )


def answer_content(*, answer: str, answered_at: datetime, deadline: datetime) -> bytes:
    return _digest(["answer", answer, _time(answered_at), _time(deadline)])


def entry_hash(
    *,
    seq: int,
    at: datetime,
    kind: str,
    call_id: str,
    gate_id: str,
    verdict: str,
    reason: str,
    shadow: bool,
    score: float | None,
    model_version: str | None,
    content_hash: bytes,
    prev_hash: bytes,
) -> bytes:
    row = [seq, _time(at), kind, call_id, gate_id, verdict, reason, shadow, score, model_version]
    return hashlib.sha256(
        prev_hash + canonical_json([*row, content_hash.hex()]).encode("ascii")
    ).digest()
