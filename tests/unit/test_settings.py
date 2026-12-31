import os
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest

from gate.api.keys import Role
from gate.settings import Settings, SettingsError

HOST, APPROVER = "h" * 40, "a" * 40
GATE = str(Path(sys.executable).with_name("gate"))
"""The installed command, as a user starts it."""


@pytest.fixture
def settings_env(tmp_path: Path) -> dict[str, str]:
    (tmp_path / "host").write_text(HOST + "\n")
    (tmp_path / "approver").write_text(APPROVER + "\n")
    return {
        "GATE_DATABASE_URL": "postgresql://gate:pass-word@127.0.0.1:1/gate",
        "GATE_HOST_KEY_FILE": str(tmp_path / "host"),
        "GATE_APPROVER_KEY_FILE": str(tmp_path / "approver"),
        "GATE_UPSTREAM_URL": "http://127.0.0.1:1/mcp",
    }


def test_defaults_are_the_safe_ones(settings_env: dict[str, str]) -> None:
    settings = Settings.from_env(settings_env)

    assert settings.shadow is False
    assert settings.hold_seconds == 120
    assert settings.model is None
    assert settings.upstream_key is None
    assert settings.keys.role_of(HOST) is Role.HOST
    assert settings.keys.role_of(APPROVER) is Role.APPROVER
    assert "password" in settings.masked_keys


@pytest.mark.parametrize(
    "name",
    ["GATE_DATABASE_URL", "GATE_HOST_KEY_FILE", "GATE_APPROVER_KEY_FILE", "GATE_UPSTREAM_URL"],
)
def test_a_missing_setting_is_named(settings_env: dict[str, str], name: str) -> None:
    del settings_env[name]

    with pytest.raises(SettingsError, match=name):
        Settings.from_env(settings_env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GATE_SHADOW", "yes please"),
        ("GATE_HOLD_SECONDS", "0"),
        ("GATE_HOLD_SECONDS", "121"),
        ("GATE_HOLD_SECONDS", "nan"),
        ("GATE_HOLD_SECONDS", "soon"),
        ("GATE_UPSTREAM_TIMEOUT", "-1"),
        ("GATE_HOST_KEY_FILE", "/does/not/exist"),
    ],
)
def test_a_wrong_setting_stops_the_start(
    settings_env: dict[str, str], name: str, value: str
) -> None:
    with pytest.raises(SettingsError, match=name):
        Settings.from_env(settings_env | {name: value})


def test_one_key_for_both_roles_is_refused(settings_env: dict[str, str]) -> None:
    both = {"GATE_APPROVER_KEY_FILE": settings_env["GATE_HOST_KEY_FILE"]}

    with pytest.raises(SettingsError):
        Settings.from_env(settings_env | both)


def test_masked_keys_can_only_be_added(settings_env: dict[str, str]) -> None:
    settings = Settings.from_env(settings_env | {"GATE_MASKED_KEYS": "Card-Number, iban"})

    assert {"cardnumber", "iban", "password"} <= settings.masked_keys


def test_keys_do_not_show_in_a_printed_settings_object(settings_env: dict[str, str]) -> None:
    shown = repr(Settings.from_env(settings_env))

    assert not any(private in shown for private in (HOST, APPROVER, "pass-word"))


def test_the_command_starts_a_gate_even_if_the_database_is_down(
    settings_env: dict[str, str], tmp_path: Path
) -> None:
    port = "18765"
    command = [GATE, "serve", "--port", port]
    with (tmp_path / "output").open("w+") as output:
        process = subprocess.Popen(  # noqa: S603
            command, env=os.environ | settings_env, stdout=output, stderr=subprocess.STDOUT
        )
        try:
            answer = None
            deadline = time.monotonic() + 30
            while answer is None and time.monotonic() < deadline:
                assert process.poll() is None, Path(output.name).read_text()
                try:
                    answer = httpx2.post(f"http://127.0.0.1:{port}/mcp", json={})
                except httpx2.ConnectError:
                    time.sleep(0.1)
            assert answer is not None
            assert answer.status_code == 401
        finally:
            process.terminate()
            process.wait(timeout=20)
        written = Path(output.name).read_text()
    assert not any(private in written for private in (HOST, APPROVER, "pass-word"))


def test_the_command_explains_a_missing_setting() -> None:
    without = {key: value for key, value in os.environ.items() if not key.startswith("GATE_")}

    done = subprocess.run(  # noqa: S603
        [GATE, "serve"],
        env=without,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 2
    assert "is not set" in done.stderr
    assert "Traceback" not in done.stderr
