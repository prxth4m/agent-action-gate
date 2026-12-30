"""A connection to PostgreSQL that can go silent, as when a network or a server hangs."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit


class Relay:
    def __init__(self, url: str) -> None:
        self._target = urlsplit(url)
        self._answers = asyncio.Event()
        self._answers.set()
        self._silent_from: bytes | None = None
        self.url = ""
        self.asked = b""
        """Everything that was sent to PostgreSQL."""

    def go_silent(self, at: bytes = b"") -> None:
        """Hold every answer back as soon as this text is sent to PostgreSQL, or now."""
        if at:
            self._silent_from = at
        else:
            self._answers.clear()

    def answer_again(self) -> None:
        self._answers.set()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        there = await asyncio.open_connection(self._target.hostname, self._target.port)

        async def ask() -> None:
            while data := await reader.read(65536):
                self.asked += data
                if self._silent_from and self._silent_from in data:
                    self._silent_from = None
                    self._answers.clear()
                there[1].write(data)

        async def answer() -> None:
            while data := await there[0].read(65536):
                await self._answers.wait()
                writer.write(data)

        both = [asyncio.create_task(ask()), asyncio.create_task(answer())]
        try:
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for work in both:
                work.cancel()
            await asyncio.gather(*both, return_exceptions=True)
            writer.close()
            there[1].close()

    @asynccontextmanager
    async def running(self) -> AsyncIterator["Relay"]:
        server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        login = f"{self._target.username}:{self._target.password}"
        self.url = f"postgresql://{login}@127.0.0.1:{port}{self._target.path}"
        try:
            yield self
        finally:
            self.answer_again()
            server.close()
            with suppress(TimeoutError):
                async with asyncio.timeout(2):
                    await server.wait_closed()
