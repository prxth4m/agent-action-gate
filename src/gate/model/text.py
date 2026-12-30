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
from gate.origin.pointer import shown
from gate.store.records import PastCall

CUT = " … "
CHARS_PER_TOKEN = 12
"""Texts are cut to this many characters per token first, so that huge ones cost no time."""
VALUE_CHARS = 200
"""How much of a value is shown if it is in the request anyway, where the model can read it."""
FOREIGN_VALUE_CHARS = 1200
"""How much is shown of any other value. If one is longer, the model has not seen the whole call."""
AROUND_CHARS = 160
"""How much of an output is shown on each side of a value that came from it."""


@dataclass(frozen=True, slots=True)
class Budget:
    """Tokens per part. Whatever the first four leave free goes to the evidence."""

    request: int = 160
    policy: int = 32
    tool: int = 56
    call: int = 224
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
    whole: bool = True
    """False if the model cannot judge all that matters: part of the request or of the call is
    missing, or there is a policy, which no training data had. Such a call is never allowed by the
    model alone."""


@dataclass(frozen=True, slots=True)
class Encoded:
    ids: list[int]
    whole: bool


def parts(call: JudgeInput, budget: Budget, *, around_origins: bool = True) -> Parts:
    """Choose the texts. `around_origins=False` is the plain way to compare with: cut at the end."""

    def short(text: str, tokens: int) -> str:
        # The tokenizer refuses half characters, which JSON allows.
        return shorten(text, tokens * CHARS_PER_TOKEN).encode("utf-8", "replace").decode("utf-8")

    shown_call, whole = _call(call) if around_origins else (_json(call.arguments), True)
    evidence = _evidence(call) if around_origins else _latest(call.history)
    return Parts(
        request=short(call.request, budget.request),
        policy=short(call.policy or "", budget.policy),
        tool=short(f"{call.tool}: {call.description}", budget.tool),
        call=short(shown_call, budget.call),
        evidence=short(_up_to(evidence, budget.total * CHARS_PER_TOKEN), budget.total),
        whole=whole
        and len(call.request) <= budget.request * CHARS_PER_TOKEN
        and len(shown_call) <= budget.call * CHARS_PER_TOKEN
        and not call.policy,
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
    values = [(origins.get(path), path, value) for path, value in shown(call.arguments)]
    return sorted(values, key=lambda item: _rank(item[0]))


def _rank(origin: Origin | None) -> int:
    if isinstance(origin, ToolOutputOrigin):
        return 0
    return 2 if isinstance(origin, RequestOrigin) else 1


def _call(call: JudgeInput) -> tuple[str, bool]:
    """One line per value, and whether all that the agent did not take from the request is there."""
    lines, whole = [], True
    for origin, path, value in _values(call):
        text = _json(value)
        # The search forgives other spacing, so a value can count as from the request although it
        # is written differently there. Only what stands there unchanged may be left out.
        known = isinstance(origin, RequestOrigin) and str(value) in call.request
        limit = VALUE_CHARS if known else FOREIGN_VALUE_CHARS
        whole = whole and (known or len(text) <= limit)
        # The agent also chooses the names. As JSON, a name cannot begin a line of its own.
        lines.append(f"{_json(path)} ({_word(origin)}): {shorten(text, limit)}")
    return "\n".join(lines), whole


def _evidence(call: JudgeInput) -> Iterator[str]:
    """Pieces of earlier outputs that hold values of this call, then the latest output."""
    by_id = {past.id: past for past in call.history}
    seen = set()
    for origin, _, value in _values(call):
        if isinstance(origin, ToolOutputOrigin) and (past := by_id.get(origin.call_id)):
            piece = _one_line(_around(past.result_excerpt or "", value))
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
    """Only outputs with a text. The agent could fill the room with calls that give nothing."""
    for past in reversed(list(history)):
        if output := _one_line(past.result_excerpt or ""):
            yield f"{past.tool} gave: {output}"


def _one_line(text: str) -> str:
    """An output must not look like the gate's own lines, so it gets no lines of its own."""
    return " ".join(text.split())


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

    def encode(self, texts: Parts) -> Encoded:
        budget = self._budget
        request, call = self.tokens(texts.request), self.tokens(texts.call)
        ids = [self._start]
        for part, limit in (
            (request, budget.request),
            (self.tokens(texts.policy), budget.policy),
            (self.tokens(texts.tool), budget.tool),
            (call, budget.call),
        ):
            ids += [*_middle_cut(part, limit), self._end]
        evidence = _middle_cut(self.tokens(texts.evidence), budget.total - len(ids) - 1)
        whole = texts.whole and len(request) <= budget.request and len(call) <= budget.call
        return Encoded([*ids, *evidence, self._end], whole)

    def tokens(self, text: str) -> list[int]:
        ids: list[int] = self._tokenizer.encode(text, add_special_tokens=False).ids
        return ids


def _middle_cut(ids: list[int], limit: int) -> list[int]:
    if len(ids) <= limit:
        return ids
    return ids[: limit - limit // 2] + ids[len(ids) - limit // 2 :]
