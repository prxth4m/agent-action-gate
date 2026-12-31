import shutil
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from pydantic import ValidationError

from gate.data.fetch import ChecksumError
from gate.model.package import CARD, MODEL, TOKENIZER, PackageError, read_card
from scripts.model.release import CONFIG, TERMS, Release, fetch, prepare, read_release

TINY = Path("tests/fixtures/tiny-judge")


@pytest.fixture
def released(tmp_path: Path) -> Iterator[tuple[Release, Path]]:
    """A prepared release on a local server. Its address could not stand in the configuration."""
    terms = tmp_path / "terms.md"
    terms.write_text("only for safety and security")
    folder = tmp_path / "release"
    release = prepare(TINY, folder, tmp_path / "release.toml", (terms,))

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(folder))) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        yield release.model_copy(update={"address": address}), folder
        server.shutdown()


def test_a_release_holds_the_model_and_its_terms(
    released: tuple[Release, Path], tmp_path: Path
) -> None:
    release, folder = released
    assert {file.name for file in folder.iterdir()} == {MODEL, TOKENIZER, CARD, "terms.md"}
    written = read_release(tmp_path / "release.toml")
    assert written == release.model_copy(update={"address": ""})


def test_the_terms_hold_the_notice_that_the_base_model_asks_for(tmp_path: Path) -> None:
    prepare(TINY, tmp_path / "release", tmp_path / "release.toml", TERMS)
    texts = [file.read_text() for file in (tmp_path / "release").iterdir() if file.suffix == ".txt"]
    assert any(
        "Copyright (c) 2025 Johns Hopkins University" in text
        and "Permission is hereby granted, free of charge" in text
        for text in texts
    )


def test_a_model_that_names_the_builders_home_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terms = tmp_path / "terms.md"
    terms.write_text("made in /home/someone/project/export.py")
    monkeypatch.setenv("HOME", "/home/someone")
    with pytest.raises(PackageError, match="names a folder of this machine"):
        prepare(TINY, tmp_path / "release", tmp_path / "release.toml", (terms,))
    assert not (tmp_path / "release").exists()


def test_preparing_again_keeps_the_address_and_overwrites_no_folder(tmp_path: Path) -> None:
    config = tmp_path / "release.toml"
    prepare(TINY, tmp_path / "one", config, ())
    config.write_text(
        config.read_text().replace('address = ""', 'address = "https://x.example/v1"')
    )

    prepare(TINY, tmp_path / "two", config, ())

    assert read_release(config).address == "https://x.example/v1"
    with pytest.raises(FileExistsError):
        prepare(TINY, tmp_path / "two", config, ())


def test_the_released_model_is_fetched_once(released: tuple[Release, Path], tmp_path: Path) -> None:
    release, folder = released
    target = tmp_path / "model"
    assert fetch(release, target)
    assert read_card(target) == read_card(TINY)

    shutil.rmtree(folder)  # what is there already needs no server
    assert fetch(release, target)


def test_a_file_that_was_changed_is_refused_and_not_kept(
    released: tuple[Release, Path], tmp_path: Path
) -> None:
    release, folder = released
    (folder / MODEL).write_bytes(b"something else")
    with pytest.raises(ChecksumError):
        fetch(release, tmp_path / "model")
    assert not (tmp_path / "model" / MODEL).exists()


def test_nothing_is_fetched_before_the_model_is_published(
    released: tuple[Release, Path], tmp_path: Path
) -> None:
    release, _ = released
    assert not fetch(release.model_copy(update={"address": ""}), tmp_path / "model")
    assert not (tmp_path / "model").exists()


@pytest.mark.parametrize("address", ["http://x.example/v1", "file:///etc", "https://x.example/ a"])
def test_only_https_addresses_can_be_configured(address: str) -> None:
    files = dict.fromkeys((MODEL, TOKENIZER, CARD), "0" * 64)
    with pytest.raises(ValidationError):
        Release(address=address, version="v1", files=files)


def test_the_committed_configuration_is_valid() -> None:
    read_release(CONFIG)
