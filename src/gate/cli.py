"""The `gate` command.

A part of the gate adds its own subcommands by having a module `gate.<part>.commands` with a
function `register(subparsers)`. Each subcommand sets `run`, a function that takes the parsed
arguments and returns the exit code. That module and the `__init__.py` of its part are imported on
every start, so both must leave heavy packages to `run`.
"""

import argparse
import importlib
import pkgutil
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from types import ModuleType

import gate


def build_parser(package: ModuleType = gate) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gate", description="Decide on every tool call of an AI agent before it runs."
    )
    parser.add_argument(
        "--version", action="version", version=f"gate {version('agent-action-gate')}"
    )
    subparsers = parser.add_subparsers(title="commands", metavar="<command>")
    for root in package.__path__:
        for part in pkgutil.iter_modules([root]):
            # Looking for the file does not import the part, which find_spec() would.
            if (Path(root) / part.name / "commands.py").is_file():
                name = f"{package.__name__}.{part.name}.commands"
                importlib.import_module(name).register(subparsers)
    return parser


def main(argv: Sequence[str] | None = None, package: ModuleType = gate) -> int:
    parser = build_parser(package)
    args = parser.parse_args(argv)
    if not hasattr(args, "run"):
        parser.print_help(sys.stderr)
        return 2
    return int(args.run(args))
