"""Things that run on this machine for a while: a web server and a throwaway PostgreSQL."""

import asyncio
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from uuid import uuid4

import psycopg
import uvicorn
from starlette.types import ASGIApp

IMAGE = "postgres:17-alpine"


@asynccontextmanager
async def serve(app: ASGIApp, host: str = "127.0.0.1") -> AsyncIterator[str]:
    """Run an app on a free local port and yield its address."""
    config = uvicorn.Config(
        app,
        host=host,
        port=0,
        log_level="error",
        timeout_graceful_shutdown=1,
        ws="none",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    running = asyncio.create_task(server.serve())
    while not server.started:
        if running.done():
            running.result()
            raise RuntimeError("the server stopped before it was ready")
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        await running


@contextmanager
def postgres(prefix: str) -> Iterator[str]:
    """A PostgreSQL in a container that is removed afterwards. Yields its address."""
    name = f"{prefix}-{uuid4().hex[:8]}"
    _docker(
        *("run", "--rm", "--detach", "--name", name, "--publish", "127.0.0.1::5432"),
        *("--env", "POSTGRES_PASSWORD=test", IMAGE, "-c", "max_connections=200"),
    )
    try:
        port = _docker("port", name, "5432/tcp").rsplit(":", 1)[1]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        deadline = time.monotonic() + 60
        while True:
            try:
                psycopg.connect(url, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        yield url
    finally:
        _docker("rm", "--force", "--volumes", name)


def _docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], check=True, capture_output=True, text=True)  # noqa: S603, S607
    return done.stdout.strip()
