import asyncio
import json
import logging
import sys
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Self

from gate.decide.judge import JudgeInput, Score, Scored
from gate.model.package import read_card
from gate.model.text import Budget, Parts, parts
from gate.model.worker import request_line

START_SECONDS = 60.0
HANG_SECONDS = 2.0
FIRST_PAUSE = 0.5
LONGEST_PAUSE = 30.0
STABLE_SECONDS = 60.0
logger = logging.getLogger("gate.model")


class JudgeNotReady(Exception):
    pass


class NotScored(Exception):
    """The model could not score this call. The worker is fine."""


class ModelJudge:
    """Scores calls in a worker process and starts a new one if it stops or hangs.

    The worker gets one call at a time. A call that waits for its turn costs the worker nothing if
    the gate gives up on it, so a burst of calls does not leave a queue of useless work behind.
    """

    def __init__(self, folder: Path, *, command: Sequence[str] | None = None) -> None:
        self.card = read_card(folder)
        self.thresholds = self.card.thresholds
        self._budget = Budget(*self.card.budget)
        self._command = command or (
            *(sys.executable, "-I", "-m", "gate.model.worker"),
            str(folder.resolve()),
            json.dumps(self.card.identity),
        )
        self._turn = asyncio.Lock()
        self._worker: Process | None = None
        self._supervisor: asyncio.Task[None] | None = None
        self._exchanges: set[asyncio.Task[Scored]] = set()
        self._number = 0

    @property
    def ready(self) -> bool:
        return self._worker is not None

    async def __aenter__(self) -> Self:
        self._supervisor = asyncio.create_task(self._supervise())
        self._supervisor.add_done_callback(_report)
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._supervisor:
            self._supervisor.cancel()
            await asyncio.wait([self._supervisor])

    async def score(self, call: JudgeInput) -> Score:
        if self._worker is None:
            raise JudgeNotReady
        texts = parts(call, self._budget, around_origins=self.card.around_origins)
        await self._turn.acquire()
        # The answer is read to the end even if nobody waits for it any more. Otherwise the next
        # call would get the score of this one.
        exchange = asyncio.create_task(self._exchange(texts))
        self._exchanges.add(exchange)
        exchange.add_done_callback(self._finished)
        scored = await asyncio.shield(exchange)
        return Score(scored.value, self.card.version, scored.whole)

    def _finished(self, exchange: asyncio.Task[Scored]) -> None:
        self._exchanges.discard(exchange)
        self._turn.release()
        if not exchange.cancelled():
            exchange.exception()  # seen here, in case the caller is gone

    async def _exchange(self, texts: Parts) -> Scored:
        worker = self._worker
        if worker is None or worker.stdin is None or worker.stdout is None:
            raise JudgeNotReady
        self._number += 1
        try:
            async with asyncio.timeout(HANG_SECONDS):
                worker.stdin.write(request_line(texts, self._number))
                await worker.stdin.drain()
                return _read(await worker.stdout.readline(), self._number)
        except NotScored:
            raise
        except BaseException:
            # It hangs, is gone or answers nonsense. In each case the next answer cannot be trusted.
            if self._worker is worker:
                self._worker = None
            _stop(worker)
            raise

    async def _supervise(self) -> None:
        pause = FIRST_PAUSE
        clock: Callable[[], float] = asyncio.get_running_loop().time
        while True:
            started = clock()
            try:
                await self._run_worker()
            except Exception as error:  # noqa: BLE001
                # For example no memory or no free file handle. That may pass. Whatever it is, the
                # gate must not stay without its judge until somebody restarts it.
                logger.warning("judge could not start: %s", type(error).__name__)
            if clock() - started > STABLE_SECONDS:
                pause = FIRST_PAUSE
            logger.warning("judge stopped, starting it again in %.1f s", pause)
            await asyncio.sleep(pause)
            pause = min(2 * pause, LONGEST_PAUSE)

    async def _run_worker(self) -> None:
        """Start a worker and wait until it ends."""
        worker = await asyncio.create_subprocess_exec(
            *self._command,
            stdin=PIPE,
            stdout=PIPE,
            stderr=DEVNULL,
            env={},  # the worker needs none of the gate's settings
        )
        try:
            if worker.stdout is None:
                raise JudgeNotReady
            async with asyncio.timeout(START_SECONDS):
                ready = await worker.stdout.readline() == b"ready\n"
            if ready:
                self._worker = worker
                logger.info("judge ready: %s", self.card.version)
                await worker.wait()
        finally:
            self._worker = None
            _stop(worker)
            await worker.wait()


def _read(line: bytes, number: int) -> Scored:
    """The answer to request `number`. Anything else is an error."""
    match json.loads(line):
        case {"number": int(answered), "error": str(kind)} if answered == number:
            raise NotScored(kind)
        case {"number": int(answered), "score": float(value), "whole": bool(whole)} if (
            answered == number
        ):
            return Scored(value, whole)
    raise ValueError("the worker gave another answer than expected")


def _report(supervisor: asyncio.Task[None]) -> None:
    if not supervisor.cancelled() and (error := supervisor.exception()):
        logger.error("judge gone until the gate is restarted: %s", type(error).__name__)


def _stop(worker: Process) -> None:
    with suppress(ProcessLookupError):
        worker.kill()
