"""The heartbeat of a gate goes on whatever happens in one of them."""

import asyncio
from typing import cast

import pytest

import gate.proxy.app
from gate.store.store import Store, StoreUnavailable

pytestmark = pytest.mark.anyio


async def test_a_fault_in_one_heartbeat_does_not_end_the_later_ones(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    faults = [StoreUnavailable("away"), RuntimeError("a mistake in the code"), None]
    third = asyncio.Event()

    class Faulty:
        async def heartbeat(self) -> None:
            fault = faults.pop(0) if faults else None
            if fault:
                raise fault
            third.set()

    monkeypatch.setattr(gate.proxy.app, "HEARTBEAT_SECONDS", 0.001)
    beating = asyncio.create_task(gate.proxy.app._beat(cast(Store, Faulty())))
    async with asyncio.timeout(2):
        await third.wait()
    beating.cancel()
    assert "a mistake in the code" in caplog.text
