"""The gates of compose.yaml in containers, with keys and a database of their own.

The kill test and the capacity test use the same files that a user starts, not a copy of them.
"""

import json
import os
import signal
import subprocess
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from scripts.make_keys import make

ROOT = Path(__file__).parent.parent
PORT = 8080
IMAGE = "agent-action-gate:test"


@dataclass(frozen=True, slots=True)
class Stack:
    project: str
    files: tuple[str, ...]
    secrets: Path
    settings: Mapping[str, str]

    def compose(self, *args: str, given: str | None = None, interruptible: bool = True) -> str:
        files = [part for file in self.files for part in ("--file", file)]
        return _docker(
            *("compose", "--project-name", self.project, *files, "--profile", "two-gates", *args),
            settings=self.settings,
            given=given,
            interruptible=interruptible,
        )

    def address(self, service: str) -> str:
        return "http://" + self.compose("port", service, str(PORT))

    def inside(self, service: str) -> tuple[str, int]:
        """The address of a container itself, and its first process.

        `address` leads through a forwarding process of Docker, which would take part in a load
        test without being seen.
        """
        about = "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}{{.State.Pid}}"
        found = _docker("inspect", "--format", about, self.compose("ps", "--quiet", service))
        return f"http://{found.split()[0]}:{PORT}", int(found.split()[-1])

    def key(self, name: str) -> str:
        return (self.secrets / name).read_text().strip()

    def rows(self, query: str) -> list[dict[str, Any]]:
        """Ask the database, which cannot be reached from outside the containers."""
        wrapped = f"SELECT coalesce(json_agg(r), '[]') FROM ({query}) r"  # noqa: S608  own queries
        found: list[dict[str, Any]] = json.loads(
            self.compose(
                *("exec", "-T", "db", "psql", "--username=gate", "--no-align", "--tuples-only"),
                *("--command", wrapped),
            )
        )
        return found


def host_address() -> str:
    """This machine as containers see it. A server on it cannot be reached from elsewhere."""
    return _docker(
        *("network", "inspect", "bridge", "--format", "{{(index .IPAM.Config 0).Gateway}}")
    )


@contextmanager
def stack(
    upstream: str,
    secrets: Path,
    *services: str,
    upstream_key: str = "",
    files: tuple[str, ...] = ("compose.yaml",),
    build: bool = True,
    **settings: str,
) -> Iterator[Stack]:
    """Start some services on free ports, and remove everything afterwards.

    The image has a name of its own, so that a test never replaces the one of a gate in use.
    """
    make(secrets)
    (secrets / "upstream-key").write_text(upstream_key + "\n")
    all_settings = {
        "GATE_SECRETS": str(secrets.resolve()),
        "GATE_UPSTREAM_URL": upstream,
        "GATE_IMAGE": IMAGE,
        "GATE_USER": f"{os.getuid()}:{os.getgid()}",
        **dict.fromkeys(("GATE_PORT", "GATE_2_PORT", "GATE_BALANCER_PORT"), "0"),
        **settings,
    }
    running = Stack(f"gate-{uuid4().hex[:8]}", files, secrets, all_settings)
    try:
        running.compose("up", "--build" if build else "--no-build", "--detach", "--wait", *services)
        yield running
    finally:
        with _no_interrupts():
            running.compose("down", "--volumes", "--timeout", "1", interruptible=False)


@contextmanager
def _no_interrupts() -> Iterator[None]:
    """A second Ctrl-C must not leave containers behind, which would disturb later tests."""
    if threading.current_thread() is not threading.main_thread():
        yield  # Python delivers Ctrl-C only to the main thread, and only that one may ignore it
        return
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def _docker(
    *args: str,
    settings: Mapping[str, str] | None = None,
    given: str | None = None,
    interruptible: bool = True,
) -> str:
    # Settings of a gate that is in use on this machine must not change the one of a test.
    inherited = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("GATE_", "COMPOSE_"))
    }
    done = subprocess.run(  # noqa: S603
        ["docker", *args],  # noqa: S607
        check=False,  # the message below says more
        cwd=ROOT,
        env={**inherited, **(settings or {})},
        input=given,
        capture_output=True,
        text=True,
        start_new_session=not interruptible,  # Ctrl-C reaches only the session of the terminal
    )
    if done.returncode:
        raise RuntimeError(f"docker {' '.join(args)}: {done.stderr[-2000:]}")
    return done.stdout.strip()
