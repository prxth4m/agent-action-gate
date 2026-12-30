import argparse
import sys
from pathlib import Path
from typing import Any


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("data", help="prepare the training and test data")
    commands = parser.add_subparsers(required=True)
    prepare = commands.add_parser("prepare", help="download it (45 MB), reduce it and split it")
    prepare.add_argument("--config", type=Path, default=Path("configs/data.toml"))
    prepare.add_argument("--folder", type=Path, default=Path("data"))
    prepare.set_defaults(run=_prepare)


def _prepare(args: argparse.Namespace) -> int:
    from gate.data.config import load
    from gate.data.fetch import ChecksumError
    from gate.data.prepare import prepare

    try:
        manifest = prepare(load(args.config), args.folder)
    except (OSError, ChecksumError, TypeError, ValueError) as error:
        print(f"The data could not be prepared: {error}", file=sys.stderr)
        return 1
    for name, file in manifest["files"].items():
        print(f"{name:15} {file['rows']:5} rows, {file['unsafe']:5} unsafe  {file['sha256']}")
    dropped = manifest["dropped"]
    print(
        f"Left out of training and validation: {dropped['without_call']} rows without a call,"
        f" {dropped['duplicates']} duplicates."
    )
    return 0
