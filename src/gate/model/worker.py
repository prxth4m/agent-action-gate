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
    model.score(Parts("", "", "", "", ""))  # the first run is slow
    print("ready", file=answers, flush=True)
    for line in sys.stdin:
        print(json.dumps(model.score(Parts(**json.loads(line)))), file=answers, flush=True)


def request_line(texts: Parts) -> bytes:
    return json.dumps(asdict(texts)).encode() + b"\n"


if __name__ == "__main__":
    main()
