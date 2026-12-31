"""The trained model as a release: `prepare` makes its files, `fetch` downloads and checks them.

Nothing here publishes anything. The owner uploads the folder that `prepare` makes and then writes
its address into configs/model-release.toml.
"""

import argparse
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Annotated
from urllib.error import URLError

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gate.data.fetch import ChecksumError, download, sha256
from gate.model.package import CARD, MODEL, TOKENIZER, PackageError, read_card

CONFIG = Path("configs/model-release.toml")
TERMS = (Path("docs/model-card.md"), Path("LICENSE"), Path("docs/licence-of-the-base-model.txt"))
RELEASED = Path("models/released")
CURRENT = Path("models/judge/current")

HEADER = """\
# The released model. `make setup` fetches it once `address` is set.
# Made by scripts/model/release.py; only `address` is written by hand: the folder, over https, that
# holds the files below, such as https://github.com/OWNER/REPOSITORY/releases/download/TAG
"""


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    address: Annotated[str, Field(pattern=r"^(https://[^\s]+[^/\s])?$")]
    """Empty as long as the model is not published."""
    version: Annotated[str, Field(pattern=r"^[\w.-]{1,64}$")]
    files: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]]


def read_release(config: Path) -> Release:
    release = Release.model_validate(tomllib.loads(config.read_text()))
    if set(release.files) != {MODEL, TOKENIZER, CARD}:
        raise ValueError(f"{config} must name exactly {MODEL}, {TOKENIZER} and {CARD}")
    return release


def prepare(model: Path, target: Path, config: Path, terms: tuple[Path, ...] = TERMS) -> Release:
    """Copy the model with its terms to a new folder, and write down the checksums."""
    card = read_card(model)
    if target.exists():
        raise FileExistsError(f"{target} exists already")
    home = str(Path.home()).encode()
    for file in (model / MODEL, model / TOKENIZER, model / CARD, *terms):
        if home in file.read_bytes():
            raise PackageError(f"{file} names a folder of this machine: {home.decode()}")
    address = read_release(config).address if config.exists() else ""
    target.mkdir(parents=True)
    for file in (*(model / name for name in (MODEL, TOKENIZER, CARD)), *terms):
        shutil.copyfile(file, target / file.name)
    files = {name: sha256(target / name) for name in (MODEL, TOKENIZER, CARD)}
    release = Release(address=address, version=card.version, files=files)
    lines = [f'address = "{address}"', f'version = "{card.version}"', "", "[files]"]
    lines += [f'"{name}" = "{checksum}"' for name, checksum in files.items()]
    config.write_text(HEADER + "\n".join(lines) + "\n")
    return release


def fetch(release: Release, target: Path) -> bool:
    """Download what is missing or different. False if the model is not published."""
    if not release.address:
        return False
    for name, checksum in release.files.items():
        download(f"{release.address}/{name}", target / name, checksum)
    if read_card(target).version != release.version:
        raise PackageError(f"{target} holds another version than {release.version}")
    return True


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    making = commands.add_parser("prepare", help="make the files of a release")
    making.add_argument("--model", type=Path, default=CURRENT)
    making.add_argument("--target", type=Path, required=True)
    commands.add_parser("fetch", help="download the released model")
    chosen = parser.parse_args(arguments)
    try:
        if chosen.command == "prepare":
            release = prepare(chosen.model, chosen.target, CONFIG)
            print(f"{release.version} is ready in {chosen.target}. Nothing was published.")
        elif fetch(read_release(CONFIG), RELEASED):
            print(f"The model is in {RELEASED}: make demo MODEL={RELEASED}")
        else:
            print("The trained model is not published yet. `make demo` works without it.")
    except (ChecksumError, PackageError, OSError, URLError, ValidationError, ValueError) as error:
        print(f"The model is not usable: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
