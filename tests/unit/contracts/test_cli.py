import importlib
import sys
from pathlib import Path

import pytest

from gate.cli import main

COMMANDS = """
def register(subparsers):
    command = subparsers.add_parser("hello")
    command.add_argument("--code", type=int, default=0)
    command.set_defaults(run=lambda args: args.code)
"""


def test_the_version_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out == "gate 0.1.0\n"


def test_no_command_shows_the_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage: gate" in capsys.readouterr().err


def test_a_part_can_add_its_own_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for part in ("with_commands", "without_commands"):
        (tmp_path / "fake_gate" / part).mkdir(parents=True)
        (tmp_path / "fake_gate" / part / "__init__.py").touch()
    (tmp_path / "fake_gate" / "__init__.py").touch()
    (tmp_path / "fake_gate" / "without_commands" / "__init__.py").write_text("import not_there")
    (tmp_path / "fake_gate" / "with_commands" / "commands.py").write_text(COMMANDS)
    monkeypatch.syspath_prepend(tmp_path)
    package = importlib.import_module("fake_gate")
    try:
        assert main(["hello"], package) == 0
        assert main(["hello", "--code", "3"], package) == 3
    finally:
        for name in [name for name in sys.modules if name.split(".")[0] == "fake_gate"]:
            del sys.modules[name]
