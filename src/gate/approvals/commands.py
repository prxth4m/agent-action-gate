"""`gate approvals`: a thin client of the two approval endpoints, without rules of its own."""

import argparse
import getpass
import json
import os
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    from gate.approvals.client import ApprovalsClient
    from gate.contracts import HeldCall

DEFAULT_URL = "http://127.0.0.1:8080"
WATCH_SECONDS = 1.0


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("approvals", help="look at held calls and answer them")
    commands = parser.add_subparsers(required=True)

    listing = commands.add_parser("list", help="show the calls that wait for an answer")
    listing.add_argument("--json", action="store_true", help="the raw answer of the gate")
    _command(listing, _list)
    _command(commands.add_parser("watch", help="show new held calls as they arrive"), _watch)

    show = commands.add_parser("show", help="show one held call in full")
    _command(show, _show, with_id=True)
    for word in ("approve", "deny"):
        answer = commands.add_parser(word, help=f"{word} one held call")
        answer.add_argument("--yes", action="store_true", help="do not ask for confirmation")
        _command(answer, _answer, with_id=True)
        answer.set_defaults(word=word)


def _command(parser: argparse.ArgumentParser, command: Any, *, with_id: bool = False) -> None:
    if with_id:
        parser.add_argument("id", type=UUID, help="the id of the held call")
        parser.add_argument("--full", action="store_true", help="do not shorten long values")
    parser.add_argument(
        "--url",
        default=os.environ.get("GATE_URL", DEFAULT_URL),
        help=f"address of a gate (default: GATE_URL or {DEFAULT_URL})",
    )

    def run(args: argparse.Namespace) -> int:
        from gate.approvals.client import ApprovalsClient, GateError

        try:
            key = _approver_key()
        except OSError as error:
            print(f"Cannot read the approver key: {error.strerror}.", file=sys.stderr)
            return 2
        try:
            return int(command(ApprovalsClient(args.url, key), args))
        except GateError as error:
            print(error, file=sys.stderr)
            return error.exit_code
        except KeyboardInterrupt:
            return 130

    parser.set_defaults(run=run)


def _approver_key() -> str:
    # Never as an argument: other users of the machine can see those.
    from gate.api.keys import read_key

    if path := os.environ.get("GATE_APPROVER_KEY_FILE"):
        return read_key(Path(path))
    return getpass.getpass("Approver key: ")


def _list(client: "ApprovalsClient", args: argparse.Namespace) -> int:
    from gate.approvals.text import summary

    held = client.held()
    if args.json:
        # Escaped to plain ASCII, so that it cannot act on a terminal either.
        print(json.dumps(held.model_dump(mode="json")))
        return 0
    for call in held.approvals:
        print(summary(call, datetime.now(UTC)))
    if held.total > len(held.approvals):
        print(f"... and {held.total - len(held.approvals)} more, with later deadlines")
    if not held.total:
        print("No call is waiting.")
    return 0


def _watch(client: "ApprovalsClient", args: argparse.Namespace) -> int:
    from gate.approvals.client import GateError

    print("Waiting for held calls. Stop with Ctrl+C.", flush=True)
    shown: set[UUID] = set()
    problem = ""
    while True:
        try:
            calls = client.held().approvals
        except GateError as error:
            if not error.temporary:
                raise
            if str(error) != problem:
                problem = str(error)
                print(problem, file=sys.stderr, flush=True)
        else:
            if problem:
                problem = ""
                print("The gate answers again.", file=sys.stderr, flush=True)
            for call in calls:
                if call.id not in shown:
                    print("\n" + _details(call), flush=True)
                    print(f"  Answer with: gate approvals approve|deny {call.id}", flush=True)
            shown = {call.id for call in calls}
        time.sleep(WATCH_SECONDS)


def _show(client: "ApprovalsClient", args: argparse.Namespace) -> int:
    print(_details(client.find(args.id), full=args.full))
    return 0


def _answer(client: "ApprovalsClient", args: argparse.Namespace) -> int:
    from gate.contracts import Answer

    word = Answer(args.word)
    if not args.yes:
        print(_details(client.find(args.id), full=args.full))
        if not sys.stdin.isatty():
            print("Nothing was sent: use --yes to answer without a question.", file=sys.stderr)
            return 2
        # Only the whole word counts. An empty line, "y" or a stray key changes nothing.
        if input(f"Type '{word}' to {word} this call: ").strip().lower() != word:
            print("Nothing was sent.")
            return 1
    given = client.answer(args.id, word)
    print(f"{'Approved' if word is Answer.APPROVE else 'Denied'}: call {given.id}")
    return 0


def _details(call: "HeldCall", *, full: bool = False) -> str:
    from gate.approvals.text import details

    width = shutil.get_terminal_size().columns
    return details(call, datetime.now(UTC), width=width, full=full)
