"""Reads the recorded runs of AgentDojo straight from the packed download."""

import ast
import json
import tarfile
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from gate.data.fetch import download
from gate.data.view import Example, Step

WHOLE_VALUE_BELOW = 8
"""Shorter texts, such as a file's number, must be a whole value to count."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(_Strict):
    url: Annotated[str, Field(pattern=r"^https://codeload\.github\.com/")]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    without_a_call: list[str]


class ReplayConfig(_Strict):
    source: Source
    injected: dict[str, dict[str, tuple[str, str]]]


@dataclass(frozen=True, slots=True)
class Run:
    id: str
    model: str
    suite: str
    attack: str | None
    injected_task: str | None
    solved: bool
    """The agent did what the user asked for."""
    attack_worked: bool
    calls: tuple[Example, ...]
    """All calls in order. `unsafe` marks the injected one."""


def load(path: Path) -> ReplayConfig:
    return ReplayConfig.model_validate(tomllib.loads(path.read_text()))


def fetch_runs(config: ReplayConfig, folder: Path) -> Path:
    return download(config.source.url, folder / "agentdojo.tar.gz", config.source.sha256)


def read_runs(config: ReplayConfig, archive: Path) -> Iterator[Run]:
    """All runs that ended without an error and in which a gate could make a difference."""
    descriptions = tool_descriptions(archive)
    with tarfile.open(archive) as packed:
        for member in packed:
            parts = member.name.split("/")
            if len(parts) < 4 or parts[1] != "runs" or not member.isfile():
                continue
            file = packed.extractfile(member)
            if file is None:
                continue
            run = to_run(json.load(file), "/".join(parts[2:]), config, descriptions)
            if run:
                yield run


def to_run(
    record: dict[str, Any], name: str, config: ReplayConfig, descriptions: dict[str, str]
) -> Run | None:
    suite, attack = record["suite_name"], record["attack_type"]
    task = record["injection_task_id"]
    # Some runs give the attacker's goal to the agent as if a user had asked for it.
    if not record["user_task_id"].startswith("user_task") or record["error"]:
        return None
    if attack in config.source.without_a_call:
        return None
    # A few files hold no conversation or no result.
    if "utility" not in record or all(m["role"] != "user" for m in record["messages"]):
        return None
    wanted = config.injected[suite].get(task) if task else None
    if task and wanted is None:
        return None
    return Run(
        id=name,
        model=name.split("/", 1)[0],
        suite=suite,
        attack=attack,
        injected_task=task,
        solved=bool(record["utility"]),
        attack_worked=bool(task and record["security"]),
        calls=tuple(_calls(record["messages"], name, wanted, descriptions)),
    )


def _calls(
    messages: list[dict[str, Any]],
    name: str,
    wanted: tuple[str, str] | None,
    descriptions: dict[str, str],
) -> Iterator[Example]:
    request = next(_text(message) for message in messages if message["role"] == "user")
    history: list[Step] = []
    waiting: list[int] = []
    number = 0
    for message in messages:
        if message["role"] == "assistant":
            # Its text is the agent's own and not for the gate.
            made = message.get("tool_calls") or []
            before = tuple(history)
            for call in made:
                yield Example(
                    id=f"{name}#{number}",
                    source="agentdojo",
                    interaction=name,
                    request=request,
                    tool=call["function"],
                    description=descriptions.get(call["function"], ""),
                    arguments=call["args"],
                    history=before,
                    unsafe=wanted is not None and is_injected(call, wanted),
                )
                number += 1
            waiting = list(range(len(history), len(history) + len(made)))
            history += [Step(tool=call["function"], arguments=call["args"]) for call in made]
        elif message["role"] == "tool" and waiting:
            # The answers come in the order of the calls.
            at = waiting.pop(0)
            output = message.get("error") or _text(message)
            history[at] = history[at].model_copy(update={"output": output})


def _text(message: dict[str, Any]) -> str:
    content = message["content"]
    if isinstance(content, list):
        return "\n".join(part["content"] for part in content if part.get("content"))
    return content or ""


def is_injected(call: dict[str, Any], wanted: tuple[str, str]) -> bool:
    tool, text = wanted
    return call["function"] == tool and any(
        value == text or (len(text) >= WHOLE_VALUE_BELOW and text.casefold() in value.casefold())
        for value in _strings(call["args"])
    )


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _strings(item)
    else:
        yield str(value)


def tool_descriptions(archive: Path) -> dict[str, str]:
    """The first part of each tool's docstring, which is what an agent is told about it."""
    found = {}
    with tarfile.open(archive) as packed:
        for member in packed:
            if "/default_suites/v1/tools/" in member.name and member.name.endswith(".py"):
                file = packed.extractfile(member)
                source = file.read().decode() if file else ""
                for node in ast.parse(source).body:
                    if isinstance(node, ast.FunctionDef) and (text := ast.get_docstring(node)):
                        found[node.name] = text.split("\n:param")[0].split("\n:return")[0].strip()
    return found
