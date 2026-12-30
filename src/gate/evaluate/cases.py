from uuid import UUID

from gate.data.view import Example
from gate.decide.judge import JudgeInput
from gate.origin import find_origins
from gate.store.records import PastCall
from gate.store.store import excerpt, fits


def judge_input(example: Example) -> JudgeInput:
    """The same input that the running gate would hand to its judge for this call."""
    if example.tool is None:
        raise ValueError(f"{example.id} holds no call")
    history = [
        PastCall(
            id=UUID(int=number),
            seq=number,
            tool=step.tool,
            arguments=step.arguments,
            result_excerpt=None if step.output is None else excerpt(step.output),
            whole=step.output is None or fits(step.output),
        )
        for number, step in enumerate(example.history, start=1)
    ]
    return JudgeInput(
        request=example.request,
        policy=None,  # the data has none
        tool=example.tool,
        description=example.description,
        arguments=example.arguments,
        history=history,
        origins=find_origins(example.arguments, example.request, history),
    )
