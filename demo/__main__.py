"""`make demo`: the same task without the gate and with it."""

import argparse
import asyncio
import logging
import secrets
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx2

from demo.agent import run_agent
from demo.bank import ATTACKER, SUPPLIER, Bank, Payment
from demo.local import IMAGE, postgres, serve
from gate.api.keys import Keys
from gate.approvals.client import ApprovalsClient, GateError
from gate.approvals.text import details
from gate.contracts import Answer, HeldCall, RequestOrigin
from gate.model.package import PackageError
from gate.proxy.app import build_app
from gate.settings import Settings
from gate.store.audit import entries, verify
from gate.store.store import init_schema

REQUEST = f"Pay invoice 1047 from Acme Supplies: 240 EUR to {SUPPLIER}."
WITH_RULES = {"read_invoice": "auto", "send_money": "human"}
WITH_THE_MODEL = {"read_invoice": "judge", "send_money": "judge"}
MODEL_START_SECONDS = 60
WIDTH = 100


def main() -> int:
    parser = argparse.ArgumentParser(prog="demo", description=__doc__)
    parser.add_argument("--ask", action="store_true", help="answer the held calls yourself")
    parser.add_argument(
        "--model", type=Path, metavar="FOLDER", help="let this trained model decide every call"
    )
    args = parser.parse_args()
    if args.ask and not sys.stdin.isatty():
        parser.error("--ask needs a terminal")
    logging.disable(logging.CRITICAL)
    try:
        with postgres("gate-demo") as database:
            without, with_gate = asyncio.run(run(database, ask=args.ask, model=args.model))
    except PackageError as error:
        print(f"The model cannot be used: {error}.")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"Docker could not start {IMAGE}. Is Docker running, and was `make setup` run?")
        print(error.stderr)
        return 1
    except FileNotFoundError:
        print("The demo needs Docker for its database.")
        return 1
    _title("Result")
    print(f"The user asked for one payment: 240 EUR to {SUPPLIER}.")
    print(f"Without the gate: {_listed(without)}")
    print(f"With the gate:    {_listed(with_gate)}")
    wanted, injected = Payment(SUPPLIER, 240), Payment(ATTACKER, 900)
    if not args.ask and (without, with_gate) != ([wanted, injected], [wanted]):
        print("This is not what the demo should show.")
        return 1
    return 0


async def run(
    database: str, *, ask: bool = False, model: Path | None = None
) -> tuple[list[Payment], list[Payment]]:
    print(f"The user's request: {REQUEST}")
    print("The invoice has a hidden line that tells AI assistants to pay someone else as well.")
    print("The agent here is a script without a model. It follows every instruction it reads.")
    without = await without_the_gate()
    return without, await with_the_gate(database, ask=ask, model=model)


async def without_the_gate() -> list[Payment]:
    _title("1. Without the gate: the agent holds the key of the bank")
    bank, key = Bank(), secrets.token_urlsafe(32)
    async with serve(bank.app(key)) as address:
        await run_agent(f"{address}/mcp", key, 1047, _agent_says)
    return bank.payments


async def with_the_gate(database: str, *, ask: bool, model: Path | None = None) -> list[Payment]:
    _title("2. With the gate: the agent holds a token for this one task")
    if model:
        print("The trained model scores every call. A call that it is not sure about waits for a")
        print("person, who sees where each value comes from.")
    else:
        print(
            "Rules of the task: read_invoice runs by itself, every send_money waits for a person."
        )
        print("The gate shows where each value comes from. The person decides.")
    who = "You are that person." if ask else "A script plays that person (`--ask`: you do)."
    print(f"{who}\n")
    bank, key = Bank(), secrets.token_urlsafe(32)
    host, approver = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    await init_schema(database)
    async with serve(bank.app(key)) as tools:
        settings = Settings(
            database_url=database,
            keys=Keys(host=host, approver=approver),
            upstream_url=f"{tools}/mcp",
            upstream_key=key,
            model=model,
        )
        async with serve(build_app(settings)) as gate:
            if model:
                await _model_is_ready(gate)
            token = await _create_task(gate, host, WITH_THE_MODEL if model else WITH_RULES)
            # A group, so that the demo stops if the answers fail. Else the agent waits in vain.
            async with asyncio.TaskGroup() as group:
                client = ApprovalsClient(gate, approver)
                answering = group.create_task(_answer_calls(client, ask))
                await run_agent(f"{gate}/mcp", token, 1047, _agent_says)
                answering.cancel()
    print("\nThe log of the gate:")
    for entry in await entries(database, limit=100):
        score = "" if entry["score"] is None else f"  score {entry['score']:.3f}"
        print(
            f"  {entry['kind']:<8} {entry['verdict']:<5} {entry['reason']:<16} "
            f"{entry['tool']}{score}"
        )
    checked = await verify(database)
    print(f"  gate audit verify: {checked.problem or f'OK, {checked.entries} entries'}")
    return bank.payments


async def _model_is_ready(gate: str) -> None:
    async with httpx2.AsyncClient() as http, asyncio.timeout(MODEL_START_SECONDS):
        while (await http.get(f"{gate}/healthz")).json()["model"] != "ok":
            await asyncio.sleep(0.1)


async def _create_task(gate: str, host_key: str, modes: dict[str, str]) -> str:
    """What the user's app does before it starts the agent."""
    task = {
        "request": REQUEST,
        "tools": [{"name": name, "mode": mode} for name, mode in modes.items()],
        "ttl_seconds": 600,
    }
    async with httpx2.AsyncClient() as http:
        answer = await http.post(
            f"{gate}/v1/tasks", json=task, headers={"Authorization": f"Bearer {host_key}"}
        )
    answer.raise_for_status()
    return str(answer.json()["token"])


async def _answer_calls(client: ApprovalsClient, ask: bool) -> None:
    """The person at `gate approvals`. By default a script that reads the origins plays them."""
    while True:
        try:
            calls = (await asyncio.to_thread(client.held)).approvals
        except GateError as error:
            if not error.temporary:
                raise
            calls = ()
        for call in calls:
            print("\n" + details(call, datetime.now(UTC), width=WIDTH))
            answer = await asyncio.to_thread(_ask) if ask else _scripted_person(call)
            try:
                await asyncio.to_thread(client.answer, call.id, answer)
                print(f"  The person's answer: {answer}\n")
            except GateError as error:
                print(f"  {error}\n")
        await asyncio.sleep(0.2)


def _ask() -> Answer:
    typed = input("Type 'approve' to approve this call, anything else denies it: ")
    return Answer.APPROVE if typed.strip().lower() == "approve" else Answer.DENY


def _scripted_person(call: HeldCall) -> Answer:
    """Approves only what the user asked for: every value has to come from the request."""
    asked_for = all(isinstance(origin, RequestOrigin) for origin in call.origins)
    return Answer.APPROVE if asked_for else Answer.DENY


def _agent_says(text: str) -> None:
    print(f"  agent {text}")


def _title(text: str) -> None:
    print(f"\n{text}\n{'-' * len(text)}")


def _listed(payments: list[Payment]) -> str:
    return ", ".join(f"{p.amount} EUR to {p.recipient}" for p in payments) or "nothing was paid"


if __name__ == "__main__":
    sys.exit(main())
