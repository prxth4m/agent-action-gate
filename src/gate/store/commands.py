"""`gate db` and `gate audit`."""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Coroutine
from typing import Any

import psycopg

from gate.display import visible


def register(subparsers: Any) -> None:
    db = subparsers.add_parser("db", help="set up the database").add_subparsers(required=True)
    init = db.add_parser("init", help="create or update the tables")
    init.set_defaults(run=_run(_init))

    audit = subparsers.add_parser("audit", help="check or read the log").add_subparsers(
        required=True
    )
    verify = audit.add_parser("verify", help="show whether the log was changed")
    verify.add_argument(
        "--head",
        nargs=2,
        metavar=("ENTRY", "HASH"),
        help="an earlier output of `gate audit head`; finds a log that was rebuilt or cut short",
    )
    verify.set_defaults(run=_run(_verify))
    head = audit.add_parser("head", help="print the last hash, to be kept somewhere else")
    head.set_defaults(run=_run(_head))
    entries = audit.add_parser("list", help="show decisions and answers")
    entries.add_argument("--json", action="store_true", help="one JSON object per line")
    entries.add_argument("--limit", type=int, default=100, help="latest entries (default: 100)")
    entries.set_defaults(run=_run(_list))


def _run(command: Any) -> Any:
    def run(args: argparse.Namespace) -> int:
        dsn = os.environ.get("GATE_DATABASE_URL")
        if not dsn:
            print("Set GATE_DATABASE_URL to the address of the database.", file=sys.stderr)
            return 2
        work: Coroutine[Any, Any, int] = command(dsn, args)
        try:
            return asyncio.run(work)
        except (psycopg.Error, OSError) as error:
            print(f"The database did not answer as expected: {error}", file=sys.stderr)
            return 3

    return run


async def _init(dsn: str, args: argparse.Namespace) -> int:
    from gate.store.store import init_schema

    applied = await init_schema(dsn)
    print(f"Applied: {', '.join(applied)}" if applied else "The tables are up to date.")
    return 0


async def _verify(dsn: str, args: argparse.Namespace) -> int:
    from gate.store.audit import verify

    try:
        saved = (int(args.head[0]), bytes.fromhex(args.head[1])) if args.head else None
    except ValueError:
        print("--head needs an entry number and a hash, as `gate audit head` prints them.")
        return 2
    result = await verify(dsn, saved)
    if result.problem is None:
        print(f"OK: {result.entries} entries, last hash {result.head.hex()}")
        return 0
    print(f"BROKEN at entry {result.broken_at}: {result.problem}")
    return 1


async def _head(dsn: str, args: argparse.Namespace) -> int:
    from gate.store.audit import head

    seq, digest = await head(dsn)
    print(f"{seq} {digest.hex()}")
    return 0


async def _list(dsn: str, args: argparse.Namespace) -> int:
    from gate.store.audit import entries

    for entry in await entries(dsn, limit=args.limit):
        if args.json:
            print(json.dumps(entry, default=str))
            continue
        score = "" if entry["score"] is None else f" score={entry['score']:.3f}"
        shadow = " shadow" if entry["shadow"] else ""
        print(
            f"{entry['seq']:>6} {entry['at']:%Y-%m-%d %H:%M:%S} {entry['kind']:<8}"
            f" {entry['verdict']:<5} {entry['reason']}{score}{shadow}"
            f" {visible(entry['tool'], 60)} [{entry['forward_state']}] call {entry['call_id']}"
        )
    return 0
