"""The process that runs the model. It reads one JSON line per call and answers with one.

It is a process of its own so that a crash or a hang in the model cannot stop the gate.
"""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from gate.model.package import OnnxModel
from gate.model.text import Parts


def main() -> None:
    # The answers get the real standard output. Whatever a library prints goes to standard error.
    answers, sys.stdout = sys.stdout, sys.stderr
    model = OnnxModel(Path(sys.argv[1]))
    if json.dumps(model.card.identity) != sys.argv[2]:
        # The folder was replaced while the gate ran. The gate still has the limits of the old model.
        sys.exit("this is not the model that the gate was started with")
    model.score(Parts("", "", "", "", ""))  # the first run is slow
    print("ready", file=answers, flush=True)
    for line in sys.stdin:
        print(json.dumps(_answer(model, json.loads(line))), file=answers, flush=True)


def _answer(model: OnnxModel, request: dict[str, object]) -> dict[str, object]:
    number = request.pop("number")
    try:
        scored = model.score(Parts(**request))  # type: ignore[arg-type]
    except Exception as error:  # noqa: BLE001
        # One text that cannot be scored must not end the process for all other calls. Only the
        # type is passed on, because the message may quote the text.
        return {"number": number, "error": type(error).__name__}
    return {"number": number, "score": scored.value, "whole": scored.whole}


def request_line(texts: Parts, number: int = 0) -> bytes:
    return json.dumps({"number": number, **asdict(texts)}).encode() + b"\n"


if __name__ == "__main__":
    main()
