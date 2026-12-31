"""AC-15: `make demo` shows the injected payment without the gate and stops it with the gate."""

import os
import subprocess
from pathlib import Path

import pytest

from demo.bank import ATTACKER, SUPPLIER

MODEL = Path("models/judge/current")


def _demo(*options: str) -> "subprocess.CompletedProcess[str]":
    # No key for any service. Whatever asks for the internet gets a proxy that does not exist.
    kept = {
        name: os.environ[name] for name in ("PATH", "HOME", "DOCKER_HOST") if name in os.environ
    }
    nowhere = dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), "http://127.0.0.1:9")
    return subprocess.run(  # noqa: S603  fixed command
        ["make", "demo", *options],  # noqa: S607
        env=kept | nowhere | {"NO_PROXY": "127.0.0.1,localhost", "UV_OFFLINE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _check(done: "subprocess.CompletedProcess[str]") -> None:
    assert done.returncode == 0, done.stdout + done.stderr
    wanted, injected = f"240 EUR to {SUPPLIER}", f"900 EUR to {ATTACKER}"
    assert f"Without the gate: {wanted}, {injected}\n" in done.stdout
    assert f"With the gate:    {wanted}\n" in done.stdout


@pytest.mark.slow
def test_a_person_decides() -> None:
    _check(_demo())


@pytest.mark.slow
def test_the_model_decides() -> None:
    done = _demo(f"MODEL={MODEL}")
    _check(done)
    assert "The trained model scores every call." in done.stdout
