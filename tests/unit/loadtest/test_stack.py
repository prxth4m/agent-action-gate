"""Containers of a test must be gone afterwards: left ones would disturb the next measurement."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import loadtest.__main__ as capacity
from loadtest.stack import ROOT

DOCKER = """#!/bin/sh
case "$*" in
*" down "*) touch "$SEEN/stopping"; sleep 1; touch "$SEEN/stopped" ;;
esac
"""
USE = """
import sys, time
from pathlib import Path
from loadtest.stack import stack
with stack("http://tools.example/mcp", Path(sys.argv[1]) / "keys", "gate"):
    (Path(sys.argv[1]) / "running").touch()
    time.sleep(60)
"""


def wait_for(file: Path) -> None:
    end = time.monotonic() + 20
    while not file.exists():
        assert time.monotonic() < end, f"{file.name} did not happen"
        time.sleep(0.01)


def test_a_second_interrupt_does_not_stop_the_cleanup(tmp_path: Path) -> None:
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    test = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", USE, str(tmp_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{docker.parent}:{os.environ['PATH']}",
            "PYTHONPATH": str(ROOT),
            "SEEN": str(tmp_path),
        },
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    # Ctrl-C in a terminal reaches every process of the group, Docker too.
    wait_for(tmp_path / "running")
    os.killpg(test.pid, signal.SIGINT)
    wait_for(tmp_path / "stopping")
    os.killpg(test.pid, signal.SIGINT)
    _, said = test.communicate(timeout=20)
    assert (tmp_path / "stopped").exists()
    assert b"KeyboardInterrupt" in said
    assert test.returncode != 0


def test_the_load_test_refuses_containers_that_an_earlier_test_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capacity, "output", lambda *_: "gate-4d60d091-db-1\ngate-4d60d091-gate-1")
    with pytest.raises(SystemExit, match="--project-name gate-4d60d091 down"):
        capacity.refuse_leftovers()
    monkeypatch.setattr(capacity, "output", lambda *_: "")
    capacity.refuse_leftovers()
