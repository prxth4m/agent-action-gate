import hashlib
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

from gate.data.config import Source, SourceFile

HOST = "https://huggingface.co"
TIMEOUT = 60


class ChecksumError(Exception):
    pass


def fetch(source: Source, file: SourceFile, folder: Path, host: str = HOST) -> Path:
    """Return the local copy of a data file."""
    url = f"{host}/datasets/{source.dataset}/resolve/{source.revision}/{file.path}"
    return download(url, folder / source.revision / file.path, file.sha256)


def download(url: str, target: Path, checksum: str) -> Path:
    """Download a file only if it is missing or not the expected one. Return its path."""
    if target.is_file() and sha256(target) == checksum:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target and renamed, so a broken download never looks like a file.
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=".download-")
    part = Path(name)
    try:
        with (
            os.fdopen(handle, "wb") as output,
            urllib.request.urlopen(url, timeout=TIMEOUT) as answer,  # noqa: S310  fixed hosts
        ):
            shutil.copyfileobj(answer, output)
        found = sha256(part)
        if found != checksum:
            raise ChecksumError(f"{target.name}: expected sha256 {checksum}, got {found}")
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)
    return target


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
