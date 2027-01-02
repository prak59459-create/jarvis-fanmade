"""Ollama and the VOICEVOX engine: where they are, and how they are started."""

import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

import httpx

from .config import Config
from .server import Server

# What starts the VOICEVOX engine
ENGINE = "run.exe" if sys.platform == "win32" else "run"

# Only a server on this computer can be started from here.
_HERE = ("127.0.0.1", "localhost", "::1")


def ollama(http: httpx.AsyncClient, config: Config) -> Server:
    """An Ollama of JARVIS's own, next to the one that the Ollama app may be running.

    Both use the same models, unless the user has chosen a folder for those of
    JARVIS. This one ends with JARVIS, however that happens, and frees the
    memory; and it can be started with settings that suit JARVIS.
    """
    program, url = ollama_program(config), http.base_url
    environment = {
        "OLLAMA_HOST": f"{url.host}:{url.port or 80}",
        # Downloads that the app has not finished are not for this one to clear away.
        "OLLAMA_NOPRUNE": "1",
        # Without this every conversation that is over stays in RAM, up to 8 GB per model.
        "LLAMA_ARG_CACHE_RAM": "0",
        # Models like the usual expert leave a copy of their memory in RAM at several places of a conversation, to be
        # able to go back there. That is 320 MB each time, and up to 32 of them.
        "LLAMA_ARG_CTX_CHECKPOINTS": "4",
        # Three work for JARVIS. When the user tries another one, none of them has to make room for it.
        "OLLAMA_MAX_LOADED_MODELS": "4",
    }
    if models := config.folders.models:
        environment["OLLAMA_MODELS"] = str(models)
    command = [program, "serve"] if program and url.host in _HERE else None
    return Server("Ollama", http, "/api/version", command, environment)


def ollama_program(config: Config) -> str | None:
    name = "ollama.exe" if sys.platform == "win32" else "ollama"
    chosen = config.folders.ollama
    return shutil.which("ollama", path=_path()) or _first(
        [*([chosen / name] if chosen else []), _local("Programs/Ollama") / name]
    )


def voicevox(http: httpx.AsyncClient, config: Config) -> Server:
    program, url = voicevox_program(config), http.base_url
    start = [program, "--host", url.host, "--port", str(url.port or 80)] if program else None
    return Server("VOICEVOX", http, "/version", start if url.host in _HERE else None)


def voicevox_program(config: Config) -> str | None:
    if chosen := config.voice.engine_path:
        return _first([Path(chosen)])
    places = [
        config.folders.voicevox / ENGINE,
        # The VOICEVOX app brings the same engine along.
        _local("Programs/VOICEVOX/vv-engine/run.exe"),
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "VOICEVOX/vv-engine/run.exe",
    ]
    return _first(places)


def _path() -> str:
    """The folders with programs, those included that came after JARVIS had been started.

    The setup of Ollama adds its own, which must be found even when the user
    has chosen another folder since.
    """
    known = os.environ.get("PATH", os.defpath)
    if sys.platform == "win32":
        import winreg

        with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            known += os.pathsep + os.path.expandvars(str(winreg.QueryValueEx(key, "Path")[0]))
    return known


def _local(path: str) -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "~/AppData/Local")).expanduser() / path


def _first(paths: list[Path]) -> str | None:
    return next((str(p) for p in paths if p.is_file()), None)
