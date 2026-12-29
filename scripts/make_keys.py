"""Make the keys and the database password that compose.yaml mounts. Existing files are kept."""

import os
import secrets
import sys
from pathlib import Path


def make(folder: Path) -> list[str]:
    folder.mkdir(mode=0o700, exist_ok=True)
    password = secrets.token_urlsafe(32)
    if (old := folder / "db-password").exists():
        password = old.read_text().strip()
    wanted = {
        "host-key": secrets.token_urlsafe(32),
        "approver-key": secrets.token_urlsafe(32),
        "upstream-key": "",  # put the key of your tool server here, if it needs one
        "db-password": password,
        "pgpass": f"db:5432:gate:gate:{password}",
    }
    made = []
    for name, value in wanted.items():
        try:
            handle = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(handle, "w") as file:
            file.write(value + "\n")
        made.append(name)
    return made


if __name__ == "__main__":
    target = Path(sys.argv[1])
    print(f"Made in {target}/: {', '.join(make(target)) or 'nothing, all files exist'}")
