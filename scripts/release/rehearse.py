"""Rehearse a release in a clean clone: install, upgrade, go back, upgrade again.

    uv run python -m scripts.release.rehearse --old 2e52860 --new HEAD

The commands are those of docs/runbook.md. After each step every earlier decision must still be
there, the log must be intact, and a call must work. Keys, database and containers are new ones and
are removed at the end; only the image `agent-action-gate` stays, built from the new version.
"""

import argparse
import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
from fastmcp import FastMCP

from demo.local import serve
from loadtest.load import HEADERS, request
from loadtest.stack import ROOT, host_address

SETUP = "make setup"
KEYS = "make keys"
START = "docker compose up --build --detach --wait"
HEAD = "docker compose exec -T gate gate audit head"
LIST = "docker compose exec -T gate gate audit list --json --limit 1000000"
STOP_GATE = "docker compose stop gate"
BACKUP = (
    "docker compose exec -T db pg_dump --username=gate --format=custom gate > .local/backup.dump"
)
RESTORE = (
    "docker compose exec -T db pg_restore --username=gate --dbname=postgres"
    " --clean --if-exists --create --exit-on-error < .local/backup.dump"
)
APPROVE = "uv run gate approvals approve"
VERIFY = "docker compose exec -T gate gate audit verify --head"
RUNBOOK = (SETUP, KEYS, START, HEAD, LIST, STOP_GATE, BACKUP, RESTORE, APPROVE, VERIFY)


class Rehearsal:
    def __init__(self, clone: Path, upstream: str) -> None:
        self._clone = clone
        self._project = f"gate-release-{uuid4().hex[:8]}"
        self._env = {
            **{name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"},
            "COMPOSE_PROJECT_NAME": self._project,
            "GATE_UPSTREAM_URL": upstream,
            "GATE_USER": f"{os.getuid()}:{os.getgid()}",
            "GATE_PORT": "0",
            "GATE_APPROVER_KEY_FILE": ".local/approver-key",
        }
        self.arrived: list[int] = []
        self._number = 0

    async def run(self, command: str) -> str:
        print(f"$ {command}", flush=True)
        return await asyncio.to_thread(self._run, command)

    def _run(self, command: str) -> str:
        done = subprocess.run(  # noqa: S603
            ["bash", "-c", command],  # noqa: S607
            check=False,  # the message below says more
            cwd=self._clone,
            env=self._env,
            capture_output=True,
            text=True,
        )
        if done.returncode:
            raise SystemExit(f"FAILED: {command}\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}")
        return done.stdout.strip()

    async def install(self, version: str) -> None:
        await self.run(f"git checkout --quiet {version}")
        await self.run(SETUP)
        await self.run(START)
        self._address = "http://" + await self.run("docker compose port gate 8080")
        self._env["GATE_URL"] = self._address

    async def work(self) -> None:
        """One call that goes through and one that a person approves. Each arrives once."""
        host_key = (self._clone / ".local/host-key").read_text().strip()
        async with httpx2.AsyncClient(timeout=60, headers=HEADERS) as http:
            health = (await http.get(f"{self._address}/healthz")).raise_for_status()
            print(f"  health: {health.text}")
            made = await http.post(
                f"{self._address}/v1/tasks",
                json={
                    "request": "Pay the invoice",
                    "tools": [{"name": "read", "mode": "auto"}, {"name": "pay", "mode": "human"}],
                    "ttl_seconds": 600,
                },
                headers={"Authorization": f"Bearer {host_key}"},
            )
            token = made.raise_for_status().json()["token"]

            async def call(tool: str) -> int:
                self._number += 1
                answer = await http.post(
                    f"{self._address}/mcp",
                    json=request(self._number, tool, {"number": self._number}),
                    headers={"Authorization": f"Bearer {token}"},
                )
                expect('"isError":false' in answer.raise_for_status().text, answer.text)
                return self._number

            before = len(self.arrived)
            first = await call("read")
            paying = asyncio.create_task(call("pay"))
            held = await self._held()
            expect(len(self.arrived) == before + 1, "the held call has not reached the tool")
            await self.run(f"{APPROVE} --yes {held}")
            second = await paying
            expect(self.arrived[before:] == [first, second], "each call arrived once")

    async def _held(self) -> str:
        for _ in range(50):
            waiting = json.loads(await self.run("uv run gate approvals list --json"))
            if waiting := waiting if isinstance(waiting, list) else waiting["approvals"]:
                return str(waiting[0]["id"])
            await asyncio.sleep(0.2)
        raise SystemExit("FAILED: no call is waiting for a person")

    async def entries(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in (await self.run(LIST)).splitlines()]

    async def intact(self, head: str, earlier: list[dict[str, Any]]) -> None:
        print("  " + await self.run(f"{VERIFY} {head}"))
        now = await self.entries()
        same = [{key: value.get(key) for key in old} for value, old in zip(now, earlier)]  # noqa: B905
        expect(len(now) >= len(earlier) and same == earlier, "every earlier decision is there")

    async def clean_up(self) -> None:
        await self.run("docker compose down --volumes --timeout 1")


def expect(met: bool, what: str) -> None:
    if not met:
        raise SystemExit(f"FAILED: {what}")
    print(f"  ok: {what}" if len(what) < 100 else "  ok")


async def rehearse(old: str, new: str) -> None:
    tools = FastMCP("tools")
    arrived: list[int] = []

    @tools.tool
    def read(number: int) -> str:
        arrived.append(number)
        return "done"

    @tools.tool
    def pay(number: int) -> str:
        arrived.append(number)
        return "done"

    (ROOT / "runs").mkdir(exist_ok=True)
    app = tools.http_app(path="/mcp", stateless_http=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "runs", prefix="release-") as folder:
        clone = Path(folder) / "clone"
        git = ["git", "clone", "--quiet", "--no-checkout", str(ROOT), str(clone)]
        subprocess.run(git, check=True)  # noqa: ASYNC221, S603
        async with serve(app, host_address()) as address:
            it = Rehearsal(clone, f"{address}/mcp")
            it.arrived = arrived
            try:
                print(f"\n1. Install the old version, {old}")
                await it.run(f"git checkout --quiet {old}")
                await it.run(KEYS)
                await it.install(old)
                await it.work()
                head, kept = await it.run(HEAD), await it.entries()

                print(f"\n2. Back up, upgrade to {new}")
                await it.run(STOP_GATE)
                await it.run(BACKUP)
                await it.install(new)
                await it.intact(head, kept)
                await it.work()
                await it.intact(head, kept)

                print(f"\n3. Go back to {old} with the backup")
                await it.run(STOP_GATE)
                await it.run(RESTORE)
                await it.install(old)
                await it.intact(head, kept)
                expect(len(await it.entries()) == len(kept), "the log is that of the backup")
                await it.work()
                head, kept = await it.run(HEAD), await it.entries()

                print(f"\n4. Upgrade to {new} again")
                await it.run(STOP_GATE)
                await it.install(new)
                await it.intact(head, kept)
                await it.work()
            finally:
                await it.clean_up()
    print("\nThe rehearsal passed.")


def _revision(name: str) -> str:
    command = ["git", "rev-parse", "--verify", f"{name}^{{commit}}"]
    done = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, help="tag or commit that is in use")
    parser.add_argument("--new", required=True, help="tag or commit to be released")
    chosen = parser.parse_args()
    asyncio.run(rehearse(_revision(chosen.old), _revision(chosen.new)))


if __name__ == "__main__":
    main()
