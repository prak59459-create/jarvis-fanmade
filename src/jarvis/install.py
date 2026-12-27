"""The setup: fetches whatever is missing. It can be run again at any time."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import config as settings
from . import downloads, services, team
from .config import Config
from .core import instant
from .core.model import ModelError
from .core.ollama import client
from .doctor import doctor
from .downloads import DownloadFailed
from .tell import OnProgress, OnTerminal, Teller
from .voice.tts import VoiceError, Voicevox

# The first start takes much longer than any other: Windows checks every new file for viruses.
_FIRST_START = 180.0
# The official installer. It fetches the program and checks who has signed it.
_OLLAMA = "https://ollama.com/install.ps1"
_PERCENT = re.compile(rb"([\d.]+)%")


def missing(config: Config) -> bool:
    """Whether the setup has something to do, as far as that shows without starting anything."""
    programs = services.ollama_program(config), services.voicevox_program(config)
    return not all(programs) or bool(downloads.missing_speech_models(config.folders.speech))


async def install(config: Config, tell: Teller | None = None) -> bool:
    tell = tell or OnTerminal()
    if (file := write_config()) is not None:
        tell.say(f"設定ファイルを作りました: {file}")
    steps: list[tuple[str, Callable[[Config, Teller], Awaitable[None]]]] = [
        ("音声認識のモデル", _speech_models),
        ("Ollama（AI モデルの実行）", _ollama),
        ("AI のモデル", _language_models),
        ("声（VOICEVOX）", _voice),
    ]
    for number, (what, step) in enumerate(steps, 1):
        tell.step(number, len(steps), what)
        try:
            await step(config, tell)
        except (DownloadFailed, ModelError, VoiceError, OSError) as error:
            tell.say(f"  失敗しました: {error}")
    tell.say("\n確認")
    return await doctor(config, tell)


def write_config() -> Path | None:
    """Gives the user a file with all settings to change; None if there is one."""
    file = settings.home() / "config.toml"
    example = settings.home() / "config.example.toml"
    if file.exists() or not example.exists():
        return None
    shutil.copyfile(example, file)
    return file


async def _speech_models(config: Config, tell: Teller) -> None:
    folder = config.folders.speech
    for download in downloads.missing_speech_models(folder):
        with tell.progress(download.name) as progress:
            await downloads.fetch(download, folder, progress)


async def _ollama(config: Config, tell: Teller) -> None:
    if program := services.ollama_program(config):
        tell.say(f"  入っています: {program}")
        return
    if sys.platform != "win32":
        raise DownloadFailed("https://ollama.com/download から入れてください。")
    with tell.progress("Ollama", "%") as progress:
        await _run_installer(_OLLAMA, config, progress)
    if not services.ollama_program(config):
        raise DownloadFailed(
            "Ollama を入れられませんでした。https://ollama.com/download から入れてください。"
        )


async def _run_installer(script: str, config: Config, on_progress: OnProgress) -> None:
    environment = {**os.environ}
    if folder := config.folders.ollama:
        environment["OLLAMA_INSTALL_DIR"] = str(folder)
    process = await asyncio.create_subprocess_exec(
        *("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {script} | iex"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=environment,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert process.stdout
    said = b""
    try:
        while piece := await process.stdout.read(4096):
            said = (said + piece)[-2000:]
            if percent := _PERCENT.findall(said):
                on_progress(round(float(percent[-1])), 100)
        if await process.wait():
            raise DownloadFailed(said.decode(errors="replace").strip()[-500:])
    finally:
        if process.returncode is None:
            process.kill()


async def _language_models(config: Config, tell: Teller) -> None:
    async with client(config.ollama_url) as http:
        server = services.ollama(http, config)
        try:
            if not await server.ensure(_FIRST_START):
                raise ModelError("Ollama が起動しません。https://ollama.com/download から入れてください。")
            for _, model in team.models(http, config).all:
                with tell.progress(model.name) as progress:
                    await model.pull(progress)
        finally:
            server.close()


async def _voice(config: Config, tell: Teller) -> None:
    async with client(config.voice.url) as http:
        engine = services.voicevox(http, config)
        if not engine.command and not await engine.version():
            with tell.progress("VOICEVOX エンジン") as progress:
                await downloads.fetch_voicevox(config.folders.voicevox, progress)
            engine = services.voicevox(http, config)
        try:
            if not await engine.ensure(_FIRST_START):
                raise VoiceError("VOICEVOX が起動しません。")
            voice = Voicevox(http, config.voice, settings.home() / "data" / "voice")
            await voice.prepare()
            phrases = instant.fixed_phrases()
            with tell.progress("よく使う返事の声", "個") as progress:
                await voice.preload(phrases, lambda made: progress(made, len(phrases)))
        finally:
            engine.close()
