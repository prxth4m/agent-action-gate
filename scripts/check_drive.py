"""Is the drive the limit of the capacity test? The same load, with the database on it and in memory.

    uv run python -m scripts.check_drive [--gates 1] [--seconds 300]

This explains a result; it is not one: a log in memory would be lost at a power cut. It takes
25 minutes and needs a laptop that does nothing else.
"""

import argparse
import asyncio
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

from loadtest.__main__ import FILES, KEY, PROFILE, refuse_leftovers, wait_until_quiet
from loadtest.bench import Bench, line
from loadtest.load import use_processors
from loadtest.stack import stack
from loadtest.tools import tool_server

DATA = "/var/lib/postgresql/data"
IN_MEMORY = """volumes:
  db: { driver_opts: { type: tmpfs, device: tmpfs, o: "size=1g" } }
"""


ROUNDS = ("drive", "memory", "drive", "memory")


async def steps(bench: Bench, warm_up: float, rate: float, seconds: float) -> str:
    await bench.step(rate, warm_up)
    return line(await bench.step(rate, seconds))


def one_round(plan: dict[str, Any], gates: int, seconds: float, *, in_memory: bool) -> None:
    rules = plan["profiles"]["rules"]
    use, rate = rules["processors"], rules["rates"]["one" if gates == 1 else "two"][0]
    settings = {
        "GATE_CPUSET": use["gate"],
        "GATE_2_CPUSET": use["gate-2"],
        "GATE_CPUS": str(use["gate_limit"]),
        "DB_CPUSET": use["db"],
        "BALANCER_CPUSET": use["balancer"],
    }
    use_processors(use["load"])
    with tempfile.TemporaryDirectory() as folder, tool_server(use["tools"]) as (tools, process):
        change = Path(folder) / "memory.yaml"
        change.write_text(IN_MEMORY)
        files = (*FILES, str(change)) if in_memory else FILES
        secrets = Path(folder) / "keys"
        with stack(
            f"{tools}/mcp", secrets, "balancer", upstream_key=KEY, files=files, **settings
        ) as running:
            if gates == 1:
                running.compose("stop", "gate-2")
                time.sleep(5)  # until nginx has noticed
            where = running.compose("exec", "-T", "db", "stat", "-f", "-c", "%T", DATA)
            bench = Bench(running, "rules", plan, gates, process)
            found = asyncio.run(steps(bench, plan["warm_up_seconds"], rate, seconds))
            print(f"{gates} gate(s), database on {where}:\n  {found}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gates", type=int, choices=(1, 2), default=2)
    parser.add_argument("--seconds", type=float, default=300)
    chosen = parser.parse_args()
    plan = tomllib.loads(PROFILE.read_text())
    for place in ROUNDS:
        refuse_leftovers()
        wait_until_quiet(plan["most_others"])
        one_round(plan, chosen.gates, chosen.seconds, in_memory=place == "memory")


if __name__ == "__main__":
    main()
