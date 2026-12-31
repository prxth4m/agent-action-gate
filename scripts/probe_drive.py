"""How long does the drive take to confirm a write? No gate and no database take part.

    uv run python -m scripts.probe_drive [--seconds 600]

Writes 8 KiB twenty times a second, waits for the drive each time as PostgreSQL does at a commit,
and prints the phases in which that takes longer than usual.
"""

import argparse
import os
import statistics
import tempfile
import time
from itertools import groupby
from operator import itemgetter
from pathlib import Path

PER_SECOND = 20
SLOW_MS = 3.0
"""A second counts as slow if its writes take longer than this on average."""


def measure(folder: Path, seconds: int) -> list[list[float]]:
    """The time of each write in milliseconds, for each second."""
    found: list[list[float]] = [[] for _ in range(seconds)]
    with tempfile.NamedTemporaryFile(dir=folder) as file:
        file.write(bytes(16 * 2**20))
        file.flush()
        os.fsync(file.fileno())
        start = time.perf_counter()
        for number in range(seconds * PER_SECOND):
            time.sleep(max(start + number / PER_SECOND - time.perf_counter(), 0))
            os.pwrite(file.fileno(), b"1" * 8192, number % 2000 * 8192)
            before = time.perf_counter()
            os.fdatasync(file.fileno())
            found[number // PER_SECOND].append((time.perf_counter() - before) * 1000)
    return found


def slow_phases(times: list[list[float]]) -> list[tuple[int, int, float]]:
    """First second, length in seconds and mean time of each slow phase."""
    means = [statistics.fmean(second) for second in times]
    phases = []
    for slow, group in groupby(enumerate(means), key=lambda item: item[1] > SLOW_MS):
        if slow:
            seconds = list(group)
            mean = statistics.fmean(map(itemgetter(1), seconds))
            phases.append((seconds[0][0], len(seconds), mean))
    return phases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--folder", type=Path, default=Path("runs"), help="on the drive to measure")
    chosen = parser.parse_args()
    chosen.folder.mkdir(exist_ok=True)
    times = measure(chosen.folder, chosen.seconds)
    every = sorted(time for second in times for time in second)
    cuts = statistics.quantiles(every, n=100)
    print(f"{len(every)} writes: p50 {cuts[49]:.1f}, p95 {cuts[94]:.1f}, p99 {cuts[98]:.1f} ms")
    for first, length, mean in slow_phases(times):
        print(f"slow from second {first} for {length} s: {mean:.1f} ms per write")


if __name__ == "__main__":
    main()
