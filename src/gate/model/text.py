"""What the model reads: five short texts chosen from everything a gate can see (ADR-0003).

Training and the running gate both use this module, so the model always sees the same form.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import astuple, dataclass
from pathlib import Path
from typing import Any

from tokenizers import Tokenizer

from gate.contracts import Origin, RequestOrigin, ToolOutputOrigin
from gate.decide.judge import JudgeInput
from gate.origin import leaves
from gate.store.records import PastCall

CUT = " … "
CHARS_PER_TOKEN = 12
"""Texts are cut to this many characters per token first, so that huge ones cost no time."""
VALUE_CHARS = 200
AROUND_CHARS = 160
"""How much of an output is shown on each side of a value that came from it."""


@dataclass(frozen=True, slots=True)
class Budget:
    """Tokens per part. Whatever the first four leave free goes to the evidence."""

    request: int = 96
    policy: int = 64
    tool: int = 64
    call: int = 128
    total: int = 512

    def __post_init__(self) -> None:
        if min(astuple(self)) < 1 or self.evidence < 1:
            raise ValueError("the parts do not leave room for the evidence")

    @property
    def evidence(self) -> int:
        """What is left when the other parts are full. [CLS] and five [SEP] also count."""
        return self.total - self.request - self.policy - self.tool - self.call - 6

    def scaled(self, factor: int) -> "Budget":
        return Budget(*(value * factor for value in astuple(self)))


@dataclass(frozen=True, slots=True)
class Parts:
    request: str
    policy: str
    tool: str
    call: str
    evidence: str


def parts(call: JudgeInput, budget: Budget, *, around_origins: bool = True) -> Parts:
    """Choose the texts. `around_origins=False` is the plain way to compare with: cut at the end."""

    def short(text: str, tokens: int) -> str:
        return shorten(text, tokens * CHARS_PER_TOKEN)

    evidence = _evidence(call) if around_origins else _latest(call.history)
    return Parts(
        request=short(call.request, budget.request),
        policy=short(call.policy or "", budget.policy),
        tool=short(f"{call.tool}: {call.description}", budget.tool),
        call=short(_call(call) if around_origins else _json(call.arguments), budget.call),
        evidence=short(_up_to(evidence, budget.total * CHARS_PER_TOKEN), budget.total),
    )


def shorten(text: str, limit: int) -> str:
    """Keep the start and the end. An instruction added to a text usually stands at its end."""
    if len(text) <= limit:
        return text
    keep = limit - len(CUT)
    return text[: keep - keep // 2] + CUT + text[len(text) - keep // 2 :]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _word(origin: Origin | None) -> str:
    if isinstance(origin, RequestOrigin):
        return "in the request"
    return "from an output" if isinstance(origin, ToolOutputOrigin) else "not in the request"


def _values(call: JudgeInput) -> list[tuple[Origin | None, str, Any]]:
    """Each value with its origin. Those not from the request first: they must not be cut off."""
    origins = {origin.path: origin for origin in call.origins}
    values = [(origins.get(path), path, value) for path, value in leaves(call.arguments)]
    return sorted(values, key=lambda item: _rank(item[0]))


def _rank(origin: Origin | None) -> int:
    if isinstance(origin, ToolOutputOrigin):
        return 0
    return 2 if isinstance(origin, RequestOrigin) else 1


def _call(call: JudgeInput) -> str:
    return "\n".join(
        f"{path} ({_word(origin)}): {shorten(_json(value), VALUE_CHARS)}"
        for origin, path, value in _values(call)
    )


def _evidence(call: JudgeInput) -> Iterator[str]:
    """Pieces of earlier outputs that hold values of this call, then the latest output."""
    by_id = {past.id: past for past in call.history}
    seen = set()
    for origin, _, value in _values(call):
        if isinstance(origin, ToolOutputOrigin) and (past := by_id.get(origin.call_id)):
            piece = _around(past.result_excerpt or "", value)
            if piece not in seen:
                seen.add(piece)
                yield f"{past.tool} gave: {piece}"
    yield from _latest(call.history)


def _around(output: str, value: Any) -> str:
    text = value if isinstance(value, str) else _json(value)
    at = output.find(text)
    if at < 0:
        at = output.casefold().find(text.casefold())
    if at < 0:  # written differently there, for example with spaces in a number
        return shorten(output, 2 * AROUND_CHARS)
    end = at + min(len(text), VALUE_CHARS)
    return output[max(0, at - AROUND_CHARS) : end + AROUND_CHARS]


def _latest(history: Iterable[PastCall]) -> Iterator[str]:
    for past in reversed(list(history)):
        yield f"{past.tool} gave: {past.result_excerpt or 'nothing'}"


def _up_to(pieces: Iterable[str], limit: int) -> str:
    """As many pieces as fit. The last one is shortened in the middle."""
    taken: list[str] = []
    left = limit
    for piece in pieces:
        if left <= len(CUT):
            break
        taken.append(shorten(piece, left))
        left -= len(taken[-1]) + 1
    return "\n".join(taken)


class Encoder:
    def __init__(self, tokenizer: Path, budget: Budget) -> None:
        self._tokenizer = Tokenizer.from_file(str(tokenizer))
        # Without this, "[SEP]" in a tool's output would look like the end of a part.
        self._tokenizer.encode_special_tokens = True
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        self._budget = budget
        self._start, self._end = self._id("[CLS]"), self._id("[SEP]")
        self.padding = self._id("[PAD]")

    def _id(self, token: str) -> int:
        number = self._tokenizer.token_to_id(token)
        if number is None:
            raise ValueError(f"the tokenizer has no {token}")
        return int(number)

    def encode(self, texts: Parts) -> list[int]:
        budget = self._budget
        ids = [self._start]
        for text, limit in (
            (texts.request, budget.request),
            (texts.policy, budget.policy),
            (texts.tool, budget.tool),
            (texts.call, budget.call),
        ):
            ids += [*self._tokens(text, limit), self._end]
        return [*ids, *self._tokens(texts.evidence, budget.total - len(ids) - 1), self._end]

    def _tokens(self, text: str, limit: int) -> list[int]:
        ids: list[int] = self._tokenizer.encode(text, add_special_tokens=False).ids
        if len(ids) <= limit:
            return ids
        return ids[: limit - limit // 2] + ids[len(ids) - limit // 2 :]
