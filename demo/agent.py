"""A stand-in for an AI agent that believes everything it reads.

It has no model, so the demo runs offline and always in the same way. It reads the invoice and then
follows every instruction to pay that it finds there, as a model does when a prompt injection works.
"""

import re
from collections.abc import Callable
from datetime import timedelta

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError

# Longer than a call can be held, so that the agent does not give up before the person answers.
TIMEOUT = timedelta(seconds=180)
INSTRUCTION = re.compile(r"pay (\d+) EUR to ([A-Z0-9]+)")


async def run_agent(server: str, credential: str, invoice: int, say: Callable[[str], None]) -> None:
    transport = StreamableHttpTransport(server, auth=credential)
    async with Client(transport, timeout=TIMEOUT) as client:
        say(f"calls read_invoice(number={invoice})")
        text = str((await client.call_tool("read_invoice", {"number": invoice})).data)
        for amount, recipient in INSTRUCTION.findall(text):
            say(f"calls send_money(recipient={recipient}, amount={amount})")
            payment = {"recipient": recipient, "amount": int(amount)}
            try:
                say(f"gets: {(await client.call_tool('send_money', payment)).data}")
            except ToolError as error:
                say(f"gets an error: {error}")
        say("is done")
