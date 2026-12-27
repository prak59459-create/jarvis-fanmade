import hashlib
import os
import zipfile
from pathlib import Path

import pytest
from conftest import StubServer

from jarvis import downloads
from jarvis.downloads import Download, DownloadFailed, fetch

CONTENT = bytes(range(256)) * 20


def described(stub: StubServer, content: bytes = CONTENT) -> Download:
    return Download(f"{stub.url}/files/model.onnx", len(content), hashlib.sha256(content).hexdigest())


async def test_fetch(stub: StubServer, home: Path) -> None:
    stub.routes["GET /files/model.onnx"] = lambda query: CONTENT
    download, folder = described(stub), home / "models"
    assert not download.present(folder)
    seen: list[tuple[int, int]] = []
    await fetch(download, folder, lambda done, size: seen.append((done, size)))
    assert download.present(folder)
    assert (folder / "model.onnx").read_bytes() == CONTENT
    assert seen[-1] == (len(CONTENT), len(CONTENT))


async def test_a_wrong_file_is_not_kept(stub: StubServer, tmp_path: Path) -> None:
    stub.routes["GET /files/model.onnx"] = lambda query: CONTENT[::-1]
    with pytest.raises(DownloadFailed, match="正しくありません"):
        await fetch(described(stub), tmp_path)
    assert os.listdir(tmp_path) == []


async def test_a_missing_file(stub: StubServer, tmp_path: Path) -> None:
    with pytest.raises(DownloadFailed, match="404"):
        await fetch(described(stub), tmp_path)


@pytest.mark.parametrize("answer", [(206, CONTENT[1000:]), CONTENT])
async def test_goes_on_where_it_stopped(stub: StubServer, tmp_path: Path, answer: object) -> None:
    """Or from the beginning, if the server can't go on."""
    (tmp_path / "model.onnx.part").write_bytes(CONTENT[:1000])
    stub.routes["GET /files/model.onnx"] = lambda query: answer
    await fetch(described(stub), tmp_path)
    assert (tmp_path / "model.onnx").read_bytes() == CONTENT


def test_unpack_replaces_what_was_there(tmp_path: Path) -> None:
    archive, target = tmp_path / "engine.vvpp", tmp_path / "engine"
    target.mkdir()
    (target / "old.txt").touch()
    with zipfile.ZipFile(archive, "w") as content:
        content.writestr("run.exe", b"program")
        content.writestr("model/0.vvm", b"voice")
    downloads._unpack(archive, target)
    assert sorted(p.name for p in target.rglob("*")) == ["0.vvm", "model", "run.exe"]
    assert not archive.exists()


def test_what_is_missing(tmp_path: Path) -> None:
    assert downloads.missing_speech_models(tmp_path) == list(downloads.SPEECH_MODELS)
    with (tmp_path / downloads.VAD.name).open("wb") as file:
        file.truncate(downloads.VAD.size)
    assert downloads.VAD not in downloads.missing_speech_models(tmp_path)
