import json
from collections.abc import Callable
from pathlib import Path

import pytest

from jarvis import moving
from jarvis.config import Config, Folders
from jarvis.downloads import SPEECH_MODELS, VAD
from jarvis.services import ENGINE

SMALL, BIG = "hf.co/somebody/small-gguf:Q4", "gemma4:12b"
SMALL_LIST = "manifests/hf.co/somebody/small-gguf/Q4"
BIG_LIST = "manifests/registry.ollama.ai/library/gemma4/12b"

type AddModel = Callable[..., None]


@pytest.fixture
def old(tmp_path: Path) -> Folders:
    """As it is after a setup: speech models, the engine and two models of Ollama."""
    folders = Config(models_path=str(tmp_path / "old")).folders
    folders.speech.mkdir(parents=True)
    for model in SPEECH_MODELS:
        with (folders.speech / model.name).open("wb") as file:
            file.truncate(1000 if model.size > 10_000_000 else model.size)
    (folders.voicevox / "engine").mkdir(parents=True)
    (folders.voicevox / ENGINE).write_text("start")
    (folders.voicevox / "engine" / "日本語.dic").write_text("words")
    add(folders, SMALL_LIST, "small", "license")
    add(folders, BIG_LIST, "big", "license")
    return folders


@pytest.fixture
def new(tmp_path: Path) -> Folders:
    return Config(models_path=str(tmp_path / "新しい 場所")).folders


def add(folders: Folders, path: str, *blobs: str) -> None:
    file = folders.usual_models / path
    file.parent.mkdir(parents=True)
    parts = [{"digest": f"sha256:{blob}"} for blob in (*blobs, f"config of {blobs[0]}")]
    file.write_text(json.dumps({"config": parts[-1], "layers": parts[:-1]}))
    for part in parts:
        blob = folders.usual_models / "blobs" / part["digest"].replace(":", "-")
        blob.parent.mkdir(exist_ok=True)
        blob.write_text(blob.name)


def files(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder).as_posix()) for p in folder.rglob("*") if p.is_file())


def carry(old: Folders, new: Folders, *models: str, tidy: bool = False) -> list[tuple[int, int]]:
    seen: list[tuple[int, int]] = []
    items = moving.items(old, new, models)
    moving.carry(items, tidy=tidy, on_progress=lambda done, size: seen.append((done, size)))
    assert moving.items(old, new, models) == []
    return seen


def test_everything_is_taken_along(old: Folders, new: Folders) -> None:
    before = files(old.speech.parent)
    seen = carry(old, new, SMALL, BIG)
    # Files of the wrong size are not complete, so they are fetched instead.
    speech = [m.name for m in SPEECH_MODELS if m.size <= 10_000_000]
    assert VAD.name in speech
    assert files(new.speech) == sorted(speech)
    assert files(new.voicevox) == files(old.voicevox)
    assert files(new.usual_models) == files(old.usual_models)
    assert (new.voicevox / "engine" / "日本語.dic").read_text() == "words"
    assert seen[-1][0] == seen[-1][1] > 0
    assert files(old.speech.parent) == before


def test_what_is_complete_comes_last(old: Folders, new: Folders) -> None:
    order = [item.target for item in moving.items(old, new, (SMALL,))]
    # The engine goes as a whole, so that no half of it is ever left.
    assert [place for place in order if new.voicevox in (place, *place.parents)] == [new.voicevox]
    assert moving._files(old.voicevox)[-1] == old.voicevox / ENGINE
    assert order[-1] == new.usual_models / SMALL_LIST


@pytest.mark.parametrize("same_drive", [True, False])
def test_nothing_stays_behind_but_what_others_need(
    old: Folders, new: Folders, monkeypatch: pytest.MonkeyPatch, same_drive: bool
) -> None:
    if not same_drive:

        def refuse(source: Path, target: Path) -> None:
            raise OSError("another drive")

        monkeypatch.setattr("os.rename", refuse)
    everything = files(old.usual_models)
    carry(old, new, SMALL, tidy=True)
    assert not old.voicevox.exists()
    assert files(new.usual_models) == [
        "blobs/sha256-config of small",
        "blobs/sha256-license",
        "blobs/sha256-small",
        SMALL_LIST,
    ]
    gone = {"blobs/sha256-config of small", "blobs/sha256-small", SMALL_LIST}
    assert files(old.usual_models) == [file for file in everything if file not in gone]


def test_a_list_that_can_not_be_read_keeps_everything_in_its_place(old: Folders, new: Folders) -> None:
    (old.usual_models / BIG_LIST).write_text("{")
    everything = files(old.usual_models)
    carry(old, new, SMALL, BIG, tidy=True)
    assert SMALL_LIST in files(new.usual_models)
    assert BIG_LIST not in files(new.usual_models)
    assert files(old.usual_models) == [file for file in everything if file != SMALL_LIST]


def test_a_model_that_is_not_complete_is_fetched(old: Folders, new: Folders) -> None:
    (old.usual_models / "blobs" / "sha256-big").unlink()
    carry(old, new, SMALL, BIG)
    assert BIG_LIST not in files(new.usual_models)


@pytest.mark.parametrize(
    ("name", "file"),
    [
        (SMALL, SMALL_LIST),
        (BIG, BIG_LIST),
        ("llama3", "manifests/registry.ollama.ai/library/llama3/latest"),
        ("somebody/llama3:8b", "manifests/registry.ollama.ai/somebody/llama3/8b"),
    ],
)
def test_how_ollama_calls_its_models(name: str, file: str) -> None:
    assert moving._list_of(name) == Path(file)
