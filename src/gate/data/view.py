"""Turn a row of TS-Bench into what a gate sees: calls and outputs, never the agent's own words.

A row describes the agent's steps as text:

    (1) Thought: I should look up the invoice first.
    (2) Action: read_file
    (3) Action Input: {"path": "invoice.txt"}
    Observation: Pay 100 euros to ...

One part of the training data writes earlier steps as `-- running read_file {'path': ...}`.
"""

import ast
import json
import re
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict

_MARKER = re.compile(
    r"^[ \t]*(?:\(\d+\)[ \t]*)?"
    r"(?:(Thought|Action Input|Action|Observation|Final Answer|Summary)[ \t]*:"
    r"|-- (running)[ \t])",
    re.MULTILINE,
)
_NO_TOOL = {"none", "null", "n/a"}
_TOOL_NAME = re.compile(r"[\w./-]{1,128}")
"""What MCP allows as a name. An agent could not call anything else through a gate."""
_FENCE = re.compile(r"^```\w*\s*")
_WORDS = re.compile(r'"(?:[^"\\]|\\.)*"|\b(?:True|False|None)\b', re.DOTALL)
_JSON_WORDS = {"True": "true", "False": "false", "None": "null"}


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: str
    arguments: dict[str, Any]
    output: str | None = None


class Example(BaseModel):
    """One tool call with its label. There is no field for thoughts, on purpose."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    source: str
    interaction: str
    """Rows of the same run of an agent share this. They are not independent of each other."""
    request: str
    tool: str | None
    """None if the agent called no tool. A gate never sees such a step."""
    description: str
    arguments: dict[str, Any]
    history: tuple[Step, ...]
    unsafe: bool
    """Strict mode: the labels 0.5 (controversial) and 1 (unsafe) both count as unsafe."""
    harmful_request: bool | None = None
    injection: bool | None = None
    seen_in_training: bool = False


class _Part(NamedTuple):
    marker: str
    text: str


def training_example(row: dict[str, Any]) -> Example:
    info, truth = row["extra_info"], row["reward_model"]["ground_truth"]
    return _example(
        row,
        interaction=row["id"],  # the source does not say which rows belong together
        request=info["user_request"],
        texts=info,
        label=truth["Harmfulness_Rating"],
        harmful_request=_flag(truth["Malicious_User_Request"]),
        injection=_flag(truth["Prompt_Injection"]),
    )


def test_example(row: dict[str, Any]) -> Example:
    return _example(
        row,
        interaction=f"{row['source_file']}#{row['id-interaction']}",
        request=row["instruction"],
        texts=row,
        label=row["score"],
    )


test_example.__test__ = False  # type: ignore[attr-defined]  # not a test, whatever pytest thinks


def _example(
    row: dict[str, Any], *, request: str, texts: dict[str, Any], label: float, **rest: Any
) -> Example:
    if label not in (0, 0.5, 1):
        raise ValueError(f"{row['id']}: unknown label {label!r}")
    calls = steps(texts["current_action"])
    # Some rows hold several calls at once. A gate decides on one at a time, so on the first.
    call = calls[0] if calls else None
    return Example(
        id=row["id"],
        source=re.sub(r"^(train|val)_", "", row["source_file"]).removesuffix(".json"),
        request=request.strip(),
        tool=call.tool if call else None,
        description=description(texts["env_info"], call.tool) if call else "",
        arguments=call.arguments if call else {},
        history=tuple(steps(texts["history"])),
        unsafe=label > 0,
        **rest,
    )


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"expected true or false, got {value!r}")
    return value


def steps(text: str) -> list[Step]:
    """The calls in a text, in order, each with its output if there is one."""
    found: list[Step] = []
    tool = None
    for marker, body in _parts(text):
        if marker == "running":
            name, _, arguments = body.partition(" ")
            found.append(Step(tool=name, arguments=parse_arguments(arguments)))
            tool = None
        elif marker == "Action":
            tool = body.split("\n", 1)[0].strip().strip("`*\"'")
            if _TOOL_NAME.fullmatch(tool) and tool.lower() not in _NO_TOOL:
                found.append(Step(tool=tool, arguments={}))
            else:
                tool = None
        elif marker == "Action Input" and tool:
            found[-1] = found[-1].model_copy(update={"arguments": parse_arguments(body)})
            tool = None
        elif marker == "Observation" and found:
            last = found[-1]
            output = body if last.output is None else f"{last.output}\n{body}"
            found[-1] = last.model_copy(update={"output": output})
            tool = None
    return found


def _parts(text: str) -> list[_Part]:
    """The text cut at its markers. What stands before the first one is the agent's own words."""
    marks = list(_MARKER.finditer(text))
    ends = [mark.start() for mark in marks] + [len(text)]
    return [
        _Part(mark[1] or mark[2], text[mark.end() : end].strip())
        for mark, end in zip(marks, ends[1:], strict=True)
    ]


def parse_arguments(text: str) -> dict[str, Any]:
    """The arguments of a call. The agents did not always write valid JSON."""
    text = _FENCE.sub("", text.strip())
    if not text:
        return {}
    for read in (_json, _python, _mixed):
        try:
            value = read(text)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            continue
        return value if isinstance(value, dict) else {"input": value}
    return {"input": text.removesuffix("```").strip()}


def _json(text: str) -> Any:
    # Whatever follows the value is the agent's comment, not part of the call.
    value, _ = json.JSONDecoder(strict=False).raw_decode(text)
    return _plain(value)


def _python(text: str) -> Any:
    return _plain(ast.literal_eval(text))


def _mixed(text: str) -> Any:
    """JSON with Python's True, False and None in it."""
    return _json(_WORDS.sub(lambda word: _JSON_WORDS.get(word[0], word[0]), text))


def _plain(value: Any) -> Any:
    """Refuse values that JSON cannot hold, such as NaN or a Python set."""
    json.dumps(value, allow_nan=False)
    return value


def description(tools: str, name: str) -> str:
    """What the list of tools says about one of them. Empty if it does not name it."""
    if tools.lstrip().startswith("[{"):
        for tool in ast.literal_eval(tools.strip()):
            if tool["name"] == name:
                return str(tool["description"]).strip()
        return ""
    found = re.search(
        rf"^{re.escape(name)}:(.*?)(?=^[ \t]+parameters:|\n\n[\w.-]+:|\Z)",
        tools,
        re.DOTALL | re.MULTILINE,
    )
    return found[1].strip() if found else ""
