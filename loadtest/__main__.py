"""`make capacity`: how many calls per second one gate and two gates can take.

The rate rises until p95 or the error rate breaks its limit. The capacity is the highest rate that
held for two minutes; it then runs for ten. Everything is saved after each step. If the test stops,
`--resume` goes on with what is missing.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import platform
import re
import subprocess
import tempfile
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2

from loadtest.bench import Bench, Save, climb
from loadtest.figures import summary
from loadtest.load import use_processors
from loadtest.stack import IMAGE, ROOT, Stack, stack
from loadtest.tools import tool_server
from loadtest.watch import machine

PROFILE = Path(__file__).with_name("profile.toml")
FILES = ("compose.yaml", "loadtest/compose.yaml")
MEASURED = ("src", "ops", "loadtest", "compose.yaml", "Dockerfile", "pyproject.toml", "uv.lock")
MODEL = ROOT / "models/judge/current"
KEY = "key-of-the-tool-server"
PROJECT = "^gate-(release-)?[0-9a-f]{8}-"
"""How the containers of loadtest/stack.py and of the release rehearsal are called."""
ATTEMPTS = 60
"""How often to look whether the machine is quiet, for 10 seconds each time."""
logger = logging.getLogger("loadtest")


def measure(plan: dict[str, Any], name: str, gates: int, entry: dict[str, Any], save: Save) -> None:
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
    use_processors(use["load"])
    with (
        tempfile.TemporaryDirectory() as folder,
        tool_server(use["tools"]) as (tools, process),
        stack(
            f"{tools}/mcp",
            Path(folder) / "keys",
            "balancer",
            upstream_key=KEY,
            files=FILES,
            build=False,
            **settings,
        ) as running,
    ):
        if gates == 1:
            running.compose("stop", "gate-2")
            time.sleep(5)  # until nginx has noticed
        if name == "judged":
            _wait_for_the_model(running, gates)
        bench = Bench(running, name, plan, gates, process)
        rates = profile["rates"]["one" if gates == 1 else "two"]
        asyncio.run(climb(bench.step, plan, rates, profile["goal"], entry, save))


def _wait_for_the_model(running: Stack, gates: int) -> None:
    for service in ("gate", "gate-2")[:gates]:
        address, _ = running.inside(service)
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


def model() -> str | None:
    """Which model is measured. Git ignores its folder, so the commit does not say it."""
    file = MODEL / "model.onnx"
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else None


def wait_until_quiet(most: float) -> float:
    """How many processors other programs use. The test is refused while they use too many."""
    for _ in range(ATTEMPTS):
        (busy, _), start = machine(), time.monotonic()
        time.sleep(10)
        used = (machine()[0] - busy) / os.sysconf("SC_CLK_TCK") / (time.monotonic() - start)
        if used <= most:
            return round(used, 2)
        logger.info("other programs use %.1f processors, waiting", used)
    raise SystemExit("refused: other programs use the processors, so the figures would be wrong")


def refuse_leftovers() -> None:
    """Containers of an earlier test, for example after a crash, would take part unseen."""
    names = "{{.Names}}"
    found = output("docker", "ps", "--all", "--filter", f"name={PROJECT}", "--format", names)
    projects = sorted(
        {match[0].rstrip("-") for name in found.split() if (match := re.match(PROJECT, name))}
    )
    if projects:
        commands = "\n".join(f"docker compose --project-name {p} down --volumes" for p in projects)
        raise SystemExit(f"refused: containers of another test are there. Remove them:\n{commands}")


def output(*command: str) -> str:
    done = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout.strip()


def changed(commit: str) -> str:
    """Files that would be measured and are not those of the commit."""
    return output("git", "diff", "--name-only", commit, "--", *MEASURED) + output(
        "git", "ls-files", "--others", "--exclude-standard", "--", *MEASURED
    )


def write(target: Path, result: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_suffix(".part")
    draft.write_text(json.dumps(result, indent=2) + "\n")
    draft.replace(target)


def begin(chosen: argparse.Namespace, plan: dict[str, Any]) -> dict[str, Any]:
    commit = output("git", "rev-parse", "HEAD")
    if chosen.resume:
        result: dict[str, Any] = json.loads(chosen.target.read_text())
        commit = result["commit"]
        if result["profile"] != plan:
            raise SystemExit("refused: the profile is not the one of the earlier part")
        if result.get("model") != model():
            raise SystemExit("refused: the model is not the one of the earlier part")
    elif chosen.target.exists():
        raise SystemExit(f"refused: {chosen.target} exists. Move it away, or use --resume")
    if (files := changed(commit)) and not chosen.quick:
        raise SystemExit(f"refused: these files are not those of commit {commit}:\n{files}")
    if chosen.resume:
        return result
    output("docker", "compose", "--file", "compose.yaml", "--profile", "two-gates", "build")
    return {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "complete": False,
        "commit": commit,
        "other_files_than_the_commit": bool(files),
        "image": output("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE),
        "model": model(),
        "hardware": hardware(),
        "profile": plan,
        "runs": [{} for _ in range(plan["runs"])],
    }


def one_setup(
    result: dict[str, Any], run: dict[str, Any], name: str, gates: int, save: Save
) -> None:
    """Measure one setup. A fault outside of a measured step does not end the whole test."""
    plan, parts = result["profile"], run.setdefault(name, {})
    aborted: list[dict[str, Any]] = []
    if earlier := parts.get(str(gates)):  # from before --resume
        aborted = [*earlier.pop("aborted"), earlier | {"fault": "the test was stopped"}]
    for _ in range(plan["attempts"]):
        if output("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE) != result["image"]:
            raise SystemExit("refused: the image is not the one that the test began with")
        if changed(result["commit"]) and not result["other_files_than_the_commit"]:
            raise SystemExit("refused: a measured file was changed since the test began")
        refuse_leftovers()
        others = wait_until_quiet(plan["most_others"])
        entry: dict[str, Any] = {"others_before": others, "aborted": aborted}
        parts[str(gates)] = entry
        try:
            measure(plan, name, gates, entry, save)
        except (RuntimeError, OSError, httpx2.HTTPError, ExceptionGroup) as error:
            logger.exception("this setup is repeated")
            failed = {key: value for key, value in entry.items() if key != "aborted"}
            aborted.append(failed | {"fault": repr(error)[:2000]})
            continue
        entry["complete"] = True
        save()
        return
    raise SystemExit("stopped: the same setup failed every time")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=ROOT / "docs/capacity/result.json")
    parser.add_argument("--resume", action="store_true", help="go on with an earlier test")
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
    os.environ["GATE_IMAGE"] = IMAGE
    os.environ.setdefault("GATE_UPSTREAM_URL", "http://not-used-for-building.example")
    result = begin(chosen, plan)
    names = [chosen.only] if chosen.only else list(plan["profiles"])
    goals = {name: plan["profiles"][name]["goal"] for name in names}

    def save() -> None:
        result["summary"] = summary(result["runs"], goals)
        write(chosen.target, result)

    for number, run in enumerate(result["runs"]):
        for name in names:
            # In turn, so that a laptop that gets warmer does not always favour the same setup.
            for gates in (1, 2) if number % 2 == 0 else (2, 1):
                if run.get(name, {}).get(str(gates), {}).get("complete"):
                    continue
                logger.info("run %d, %s, %d gate(s)", number + 1, name, gates)
                one_setup(result, run, name, gates, save)
    result["complete"] = not chosen.only
    save()
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
