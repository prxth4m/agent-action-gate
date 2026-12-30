"""`make capacity`: how many calls per second one gate and two gates can take.

The rate rises until p95 or the error rate breaks its limit. The capacity is the last rate that
held; it then runs for ten minutes.
"""

import argparse
import asyncio
import json
import logging
import math
import os
import platform
import subprocess
import tempfile
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2

from loadtest.figures import figures, holds, spread
from loadtest.load import request, send, use_processors
from loadtest.stack import ROOT, Stack, stack
from loadtest.tools import TEXT, tool_server

PROFILE = Path(__file__).with_name("profile.toml")
FILES = ("compose.yaml", "loadtest/compose.yaml")
MODEL = ROOT / "models/judge/current"
KEY = "key-of-the-tool-server"
FEWEST_TASKS = 50
"""One task may only make two calls at once, which would limit the load."""
ATTEMPTS = 60
"""How often to look whether the machine is quiet, for 10 seconds each time."""
PARTS = ("gate", "gate-2", "db", "balancer")
logger = logging.getLogger("loadtest")


class Bench:
    """One setup under load: a profile with one or two gates."""

    def __init__(self, stack: Stack, name: str, plan: dict[str, Any], gates: int) -> None:
        self._stack = stack
        self._judged = name == "judged"
        self._plan = plan
        self._profile = plan["profiles"][name]
        self._parts = [part for part in PARTS if gates == 2 or part != "gate-2"]
        self._address = stack.address("balancer")
        self._sent = 0

    async def tokens(self, calls: int) -> list[str]:
        """Enough tasks for these calls. For the model, each has already read a long text."""
        text = TEXT[:3000]
        mode = "judge" if self._judged else "auto"
        body = {
            "request": text,
            "policy": text if self._judged else None,
            "tools": [{"name": tool, "mode": mode} for tool in ("lookup", "read")],
            "ttl_seconds": 3600,
        }
        found = []
        host = {"Authorization": f"Bearer {self._stack.key('host-key')}"}
        async with httpx2.AsyncClient(timeout=30) as http:
            for _ in range(max(math.ceil(calls / self._plan["calls_per_task"]), FEWEST_TASKS)):
                made = await http.post(f"{self._address}/v1/tasks", json=body, headers=host)
                made.raise_for_status()
                found.append(made.json()["token"])
                if self._judged:
                    headers = {
                        "Authorization": f"Bearer {found[-1]}",
                        "Accept": "application/json, text/event-stream",
                    }
                    read = await http.post(
                        f"{self._address}/mcp", json=request(0, "read", {}), headers=headers
                    )
                    read.raise_for_status()
        return found

    async def step(self, rate: float, seconds: float) -> dict[str, Any]:
        # Every step begins with new tasks, so that a long history does not slow down later ones.
        tokens = await self.tokens(round(rate * seconds))
        before, last = self._processor_seconds(), self._last_entry()
        waits = asyncio.create_task(self._watch_waits())
        times = await send(
            self._address,
            tokens,
            rate,
            seconds,
            arguments={"note": TEXT[:1000]} if self._judged else {},
            timeout=self._plan["timeout_seconds"],
            first=self._sent,
        )
        self._sent += len(times)
        waits.cancel()
        used = self._processor_seconds()
        found = figures(times, seconds)
        # Shadow mode forwards a call that the model did not score. That is a failure here.
        found["not_scored"] = self._not_scored(last) if self._judged else 0
        found["held"] = holds(
            found, p95_ms=self._profile["p95_ms"], most_errors=self._plan["most_errors"]
        )
        found["processors"] = {
            part: round((used[part] - before[part]) / seconds, 2) for part in self._parts
        }
        found["writers_waiting"] = self._waiting
        return {"rate": rate, "seconds": seconds, **found}

    async def _watch_waits(self) -> None:
        """How many writers wait for the lock of the log and for the disk, on average."""
        seen: list[dict[str, int]] = []
        self._waiting: dict[str, float] = {}
        query = """
            SELECT count(*) FILTER (WHERE wait_event = 'advisory') AS log,
                   count(*) FILTER (WHERE wait_event = 'WalSync') AS disk
            FROM pg_stat_activity"""
        while True:
            seen += await asyncio.to_thread(self._stack.rows, query)
            for reason in ("log", "disk"):
                self._waiting[reason] = round(sum(row[reason] for row in seen) / len(seen), 2)
            await asyncio.sleep(0.5)

    def _processor_seconds(self) -> dict[str, float]:
        used = {}
        for part in self._parts:
            lines = self._stack.compose("exec", "-T", part, "cat", "/sys/fs/cgroup/cpu.stat")
            stat = dict(line.split() for line in lines.splitlines())
            used[part] = int(stat["usage_usec"]) / 1e6
        return used

    def _last_entry(self) -> int:
        return int(self._stack.rows("SELECT coalesce(max(seq), 0) AS n FROM log")[0]["n"])

    def _not_scored(self, last: int) -> int:
        query = f"SELECT count(*) AS n FROM log WHERE seq > {last} AND score IS NULL"  # noqa: S608
        return int(self._stack.rows(query)[0]["n"])


async def _climb(
    bench: Bench, plan: dict[str, Any], goal: float, rates: list[float]
) -> dict[str, Any]:
    await bench.step(rates[0], plan["warm_up_seconds"])
    steps: list[dict[str, Any]] = []
    for rate in rates:
        steps.append(await bench.step(rate, plan["step_seconds"]))
        logger.info("  %s", _line(steps[-1]))
        if not steps[-1]["held"]:
            break
    held = [step["rate"] for step in steps if step["held"]]
    result = {"steps": steps, "capacity": held[-1] if held else 0}
    # If the capacity does not last for ten minutes, the goal of the SPEC is tried by itself.
    long = []
    for rate in dict.fromkeys(held[-1:] + [rate for rate in held if rate == goal]):
        long.append(await bench.step(rate, plan["long_seconds"]))
        logger.info("  long: %s", _line(long[-1]))
        if long[-1]["held"]:
            break
    return {**result, "long": long}


def _line(step: dict[str, Any]) -> str:
    return (
        f"{step['rate']:g}/s: p50 {step['p50_ms']} p95 {step['p95_ms']} p99 {step['p99_ms']} ms,"
        f" errors {step['error_rate']:.2%}, not scored {step['not_scored']}, processors {step['processors']},"
        f" writers waiting {step['writers_waiting']}, held {step['held']}"
    )


def measure(plan: dict[str, Any], name: str, gates: int) -> dict[str, Any]:
    profile = plan["profiles"][name]
    use = profile["processors"]
    settings = {
        "GATE_CPUSET": use["gate"],
        "GATE_2_CPUSET": use["gate-2"],
        "GATE_CPUS": str(use["gate_limit"]),
        "DB_CPUSET": use["db"],
        "BALANCER_CPUSET": use["balancer"],
    }
    if name == "judged":
        settings |= {"GATE_MODEL_FOLDER": str(MODEL), "GATE_SHADOW": "true"}
    with (
        tempfile.TemporaryDirectory() as folder,
        tool_server(use["tools"]) as tools,
        stack(
            f"{tools}/mcp",
            Path(folder) / "keys",
            "balancer",
            upstream_key=KEY,
            files=FILES,
            **settings,
        ) as running,
    ):
        if gates == 1:
            running.compose("stop", "gate-2")
            time.sleep(5)  # until nginx has noticed
        if name == "judged":
            _wait_for_the_model(running, gates)
        rates = profile["rates"]["one" if gates == 1 else "two"]
        return asyncio.run(_climb(Bench(running, name, plan, gates), plan, profile["goal"], rates))


def _wait_for_the_model(running: Stack, gates: int) -> None:
    for service in ("gate", "gate-2")[:gates]:
        address = running.address(service)
        end = time.monotonic() + 60
        while httpx2.get(f"{address}/healthz").json()["model"] != "ok":
            if time.monotonic() > end:
                raise RuntimeError(f"the model of {service} does not start")
            time.sleep(0.5)


def hardware() -> dict[str, Any]:
    names = [
        line.split(":", 1)[1].strip()
        for line in Path("/proc/cpuinfo").read_text().splitlines()
        if line.startswith("model name")
    ]
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    return {
        "processor": names[0] if names else platform.machine(),
        "threads": os.cpu_count(),
        "memory_gib": round(memory, 1),
        "system": platform.platform(),
    }


def busy(seconds: float) -> float:
    """The share of all processors in use during these seconds."""

    def read() -> tuple[int, int]:
        # user, nice, system, idle, waiting for the disk, and so on
        values = [
            int(value) for value in Path("/proc/stat").read_text().split("\n")[0].split()[1:9]
        ]
        return sum(values), values[3] + values[4]

    total, idle = read()
    time.sleep(seconds)
    total_after, idle_after = read()
    return 1 - (idle_after - idle) / (total_after - total)


def wait_until_quiet(most: float) -> float:
    for _ in range(ATTEMPTS):
        if (share := busy(10)) <= most:
            return share
        logger.info("the machine is busy (%.0f %%), waiting", share * 100)
    raise SystemExit("refused: other programs use the processors, so the figures would be wrong")


def write(target: Path, result: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + "\n")


def summary(runs: list[dict[str, Any]], names: list[str]) -> dict[str, Any]:
    """Median and spread of the runs, and how much a second gate brings."""
    found: dict[str, Any] = {}
    for name in names:
        one, two = ([run[name][gates]["capacity"] for run in runs] for gates in ("1", "2"))
        found[name] = {"one_gate": spread(one), "two_gates": spread(two)}
        if all(one):
            found[name]["two_over_one"] = spread(
                [round(b / a, 2) for a, b in zip(one, two, strict=True)]
            )
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=ROOT / "docs/capacity/result.json")
    parser.add_argument("--quick", action="store_true", help="10-second steps, to try it out")
    parser.add_argument("--only", choices=("rules", "judged"))
    chosen = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logger.setLevel(logging.INFO)
    plan = tomllib.loads(PROFILE.read_text())
    if chosen.quick:
        if chosen.target == parser.get_default("target"):
            parser.error("--quick needs another --target: its figures are not a result")
        plan |= {"runs": 1, "step_seconds": 10, "long_seconds": 20, "warm_up_seconds": 3}
    git = ["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"]
    commit = subprocess.run(git, cwd=ROOT, check=True, capture_output=True, text=True)  # noqa: S603
    result: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit.stdout.strip(),
        "hardware": hardware(),
        "profile": plan,
        "runs": [],
    }
    names = [chosen.only] if chosen.only else list(plan["profiles"])
    for number in range(plan["runs"]):
        run: dict[str, Any] = {"busy_before": round(wait_until_quiet(plan["most_busy"]), 3)}
        result["runs"].append(run)
        for name in names:
            load = plan["profiles"][name]["processors"]["load"]
            run[name] = {}
            for gates in (1, 2):
                logger.info("run %d, %s, %d gate(s)", number + 1, name, gates)
                use_processors(load)
                run[name][str(gates)] = measure(plan, name, gates)
                write(chosen.target, result)  # so that a stop later does not lose it
    result["summary"] = summary(result["runs"], names)
    write(chosen.target, result)
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
