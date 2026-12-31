"""What the machine does during a step: who uses the processors, and what the database waits for."""

import asyncio
import math
import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loadtest.stack import Stack

TICK = 1 / os.sysconf("SC_CLK_TCK")
LOOK_EVERY = 0.5
_WAITS = """
SELECT count(*) FILTER (WHERE wait_event = 'advisory'),
       count(*) FILTER (WHERE wait_event = 'WalSync')
FROM pg_stat_activity \\watch i={every} c={times}
"""


@dataclass(frozen=True, slots=True)
class Reading:
    at: float
    awake: float
    """The clock that stands still while the machine sleeps."""
    machine: float
    """Seconds that all processors together have worked. So are the parts."""
    parts: Mapping[str, float]


class Watch:
    def __init__(self, stack: Stack, containers: Sequence[str], processes: dict[str, int]) -> None:
        self._stack = stack
        self._processes = processes
        self._containers = {}
        for name in containers:
            _, pid = stack.inside(name)
            group = Path(f"/proc/{pid}/cgroup").read_text().strip().split("::", 1)[1]
            self._containers[name] = Path(f"/sys/fs/cgroup{group}/cpu.stat")

    def read(self) -> Reading:
        parts = {name: _container(path) for name, path in self._containers.items()}
        parts |= {name: _process(pid) for name, pid in self._processes.items()}
        busy, _ = machine()
        return Reading(
            time.clock_gettime(time.CLOCK_BOOTTIME), time.monotonic(), busy * TICK, parts
        )

    async def waits(self, seconds: float) -> dict[str, float] | None:
        """How many writers wait for the lock of the log and for the disk, on average.

        One `psql` for the whole step, because starting one each time would itself be load.
        """
        query = _WAITS.format(every=LOOK_EVERY, times=math.ceil(seconds / LOOK_EVERY))
        arguments = ("exec", "-T", "db", "psql", "--username=gate", "-At", "--field-separator= ")
        output = await asyncio.to_thread(self._stack.compose, *arguments, given=query)
        rows = re.findall(r"^(\d+) (\d+)$", output, re.MULTILINE)
        if not rows:
            return None
        return {
            reason: round(sum(int(row[index]) for row in rows) / len(rows), 2)
            for index, reason in enumerate(("log", "disk"))
        }


def compare(before: Reading, after: Reading) -> dict[str, Any]:
    """Processors in use on average: by each part of the test, and by everything else."""
    seconds = after.at - before.at
    parts = {name: after.parts[name] - before.parts[name] for name in before.parts}
    others = after.machine - before.machine - sum(parts.values())
    return {
        "processors": {name: round(used / seconds, 2) for name, used in parts.items()},
        "processors_of_others": round(max(others, 0) / seconds, 2),
        "slept_seconds": round(seconds - (after.awake - before.awake), 1),
    }


def machine() -> tuple[int, int]:
    """Ticks that the processors have worked, and all ticks."""
    # user, nice, system, idle, waiting for the disk, two kinds of interrupts, stolen
    first = Path("/proc/stat").read_text().split("\n", 1)[0]
    ticks = [int(value) for value in first.split()[1:9]]
    return sum(ticks) - ticks[3] - ticks[4], sum(ticks)


def _container(path: Path) -> float:
    return int(path.read_text().split()[1]) / 1e6  # the first line is usage_usec


def _process(pid: int) -> float:
    # The name in the second field may contain spaces, so count from its closing bracket.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) * TICK
