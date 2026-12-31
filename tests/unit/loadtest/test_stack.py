"""Containers of a test must be gone afterwards: left ones would disturb the next measurement."""

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import loadtest.__main__ as capacity
from loadtest.stack import ROOT, stack

pytestmark = pytest.mark.anyio

DOCKER = """#!/bin/sh
env | grep -E "^(GATE|COMPOSE)_" > "$SEEN/settings"
case "$*" in
*" down "*) touch "$SEEN/stopping"; sleep 1; touch "$SEEN/stopped" ;;
esac
"""
LEFT = "gate-4d60d091-db-1\ngate-4d60d091-gate-1\ngate-release-0a1b2c3d-db-1"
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


@pytest.fixture
def docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Docker that only leaves traces, first in the search path."""
    program = tmp_path / "bin" / "docker"
    program.parent.mkdir()
    program.write_text(DOCKER)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("SEEN", str(tmp_path))
    return tmp_path


async def test_a_test_in_another_thread_is_cleaned_up_too(docker: Path) -> None:
    """As in tests/acceptance/test_two_gates.py. Only the main thread may change signals."""
    running = stack("http://tools.example/mcp", docker / "keys", "gate")
    await asyncio.to_thread(running.__enter__)
    await asyncio.to_thread(running.__exit__, None, None, None)
    assert (docker / "stopped").exists()


def test_settings_of_a_gate_in_use_do_not_reach_the_one_of_a_test(
    docker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GATE_SHADOW", "true")
    monkeypatch.setenv("COMPOSE_PROFILES", "monitoring")
    with stack("http://tools.example/mcp", docker / "keys", "gate", GATE_CPUS="1"):
        settings = (docker / "settings").read_text().splitlines()
    assert "GATE_CPUS=1" in settings
    assert not [line for line in settings if line.startswith(("GATE_SHADOW=", "COMPOSE_"))]


def test_a_second_interrupt_does_not_stop_the_cleanup(docker: Path) -> None:
    test = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", USE, str(docker)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    # Ctrl-C in a terminal reaches every process of the group, Docker too.
    wait_for(docker / "running")
    os.killpg(test.pid, signal.SIGINT)
    wait_for(docker / "stopping")
    os.killpg(test.pid, signal.SIGINT)
    _, said = test.communicate(timeout=20)
    assert (docker / "stopped").exists()
    assert b"KeyboardInterrupt" in said
    assert test.returncode != 0


def test_the_load_test_refuses_containers_that_an_earlier_test_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capacity, "output", lambda *_: LEFT)
    with pytest.raises(SystemExit) as refused:
        capacity.refuse_leftovers()
    assert [line.split()[3] for line in str(refused.value).splitlines()[1:]] == [
        "gate-4d60d091",
        "gate-release-0a1b2c3d",
    ]
    monkeypatch.setattr(capacity, "output", lambda *_: "")
    capacity.refuse_leftovers()
