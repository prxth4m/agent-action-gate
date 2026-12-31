"""The health check of compose.yaml runs inside the gate's container, on the gate's processor."""

import json
import os
import subprocess
from pathlib import Path

import anyio
import pytest
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from demo.local import serve

ROOT = Path(__file__).parents[2]
MOST_SECONDS = 0.03
"""Processor time of one check. Loading an HTTP library in Python took about 0.16."""


def _command() -> list[str]:
    config = ["docker", "compose", "--file", "compose.yaml", "config", "--format", "json"]
    env = {**os.environ, "GATE_UPSTREAM_URL": "http://unused.example/mcp"}
    done = subprocess.run(  # noqa: S603
        config, cwd=ROOT, env=env, check=True, capture_output=True, text=True
    )
    kind, *command = json.loads(done.stdout)["services"]["gate"]["healthcheck"]["test"]
    assert kind == "CMD"
    # Compose prints a dollar sign as it must be written in the file.
    return [part.replace("$$", "$") for part in command]


@pytest.mark.anyio
@pytest.mark.parametrize(("status", "healthy"), [(200, True), (503, False)])
async def test_the_check_tells_a_healthy_gate_from_a_sick_one(status: int, healthy: bool) -> None:
    async def answer(_: object) -> Response:
        return Response(status_code=status)

    async with serve(Starlette(routes=[Route("/healthz", answer)])) as address:
        port = address.rsplit(":", 1)[1]
        command = [part.replace("8080", port) for part in _command()]
        done = await anyio.run_process(command, check=False)
    assert (done.returncode == 0) is healthy


def test_the_check_fails_without_a_gate() -> None:
    command = [part.replace("8080", "1") for part in _command()]
    assert subprocess.run(command, check=False, capture_output=True).returncode != 0  # noqa: S603


def test_the_check_takes_hardly_any_processor_time() -> None:
    command = [part.replace("8080", "1") for part in _command()]
    before = os.times()
    for _ in range(5):
        subprocess.run(command, check=False, capture_output=True)  # noqa: S603
    after = os.times()
    used = after.children_user + after.children_system
    used -= before.children_user + before.children_system
    assert used / 5 < MOST_SECONDS
