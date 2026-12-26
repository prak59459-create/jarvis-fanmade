"""`jarvis doctor`: goes through everything JARVIS needs and says what is missing."""

import asyncio
import platform
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

from . import autostart, downloads, services, system, team
from . import config as settings
from .config import Config
from .core import instant
from .core.cloud import Provider, check_key, internet, models_of
from .core.model import ModelError
from .core.ollama import client
from .voice.sound import AudioError
from .voice.tts import VoiceError, Voicevox

_SETUP = "setup.bat を実行してください。"
_SOUND = "Windows のサウンド設定を確認してください。jarvis.bat --text なら文字だけで使えます。"
_VC_RUNTIME = "https://aka.ms/vs/17/release/vc_redist.x64.exe を入れてください。"


@dataclass(frozen=True)
class Finding:
    what: str
    ok: bool
    detail: str
    advice: str = ""
    needed: bool = True


async def doctor(config: Config) -> bool:
    """Prints a line for everything; True if JARVIS can do all it should."""
    findings = [_computer(), _gpu(), _speech_models()]
    show(findings)
    async with AsyncExitStack() as at_end:
        for check in (_ollama(at_end, config), _cloud(config), _voicevox(at_end, config)):
            found = await check
            show(found)
            findings += found
    show([_autostart()])
    found = sound(config)
    show(found)
    findings += found
    missing = [f for f in findings if f.needed and not f.ok]
    print("\n足りないものがあります。" if missing else "\nすべてそろっています。")
    return not missing


def show(findings: list[Finding]) -> None:
    for f in findings:
        mark = "OK" if f.ok else "NG" if f.needed else "--"
        print(f"[{mark}] {f.what}: {f.detail}", flush=True)
        if f.advice and not f.ok:
            print(f"     → {f.advice}", flush=True)


def _computer() -> Finding:
    detail = f"{system.summary()} / Python {platform.python_version()}"
    return Finding("パソコン", sys.maxsize > 2**32, detail, "64 ビット版の Windows が必要です。")


def _gpu() -> Finding:
    found = system.gpu()
    if not found:
        return Finding("GPU", False, "NVIDIA の GPU が見つかりません（本格処理が遅くなります）", needed=False)
    return Finding("GPU", True, f"{found.name} / VRAM {found.total} MiB / ドライバ {found.driver}")


def _speech_models() -> Finding:
    missing = downloads.missing_speech_models()
    detail = f"{len(missing)} 個のファイルが足りません" if missing else str(downloads.folder())
    return Finding("音声認識のモデル", not missing, detail, _SETUP)


async def _ollama(at_end: AsyncExitStack[Any], config: Config) -> list[Finding]:
    http = await at_end.enter_async_context(client(config.ollama_url))
    server = services.ollama(http)
    at_end.callback(server.close)
    if not await server.ensure():
        return [Finding("Ollama", False, "動いていません" if server.command else "入っていません", _SETUP)]
    findings = [Finding("Ollama", True, f"{await server.version()}（{config.ollama_url}）")]
    for what, model in team.models(http, config).all:
        try:
            there = await model.installed()
        except ModelError as error:
            findings.append(Finding(what, False, str(error)))
            continue
        findings.append(Finding(what, there, model.name if there else f"{model.name} がありません", _SETUP))
    return findings


async def _cloud(config: Config) -> list[Finding]:
    async def look(provider: Provider, key: str | None) -> Finding:
        what = f"クラウド: {provider.name}"
        advice = f"使うなら jarvis.bat key {provider.id} でAPIキーを登録してください。"
        if not key:
            return Finding(what, False, "APIキーがありません（なくても動きます）", advice, needed=False)
        async with internet(provider, key) as http:
            try:
                await check_key(http, provider)
                return Finding(what, True, f"使えます（{len(await models_of(http))} モデル）")
            except ModelError as error:
                return Finding(what, False, str(error), advice, needed=False)

    return list(await asyncio.gather(*(look(provider, key) for provider, key in team.services(config))))


async def _voicevox(at_end: AsyncExitStack[Any], config: Config) -> list[Finding]:
    http = await at_end.enter_async_context(client(config.voice.url))
    engine = services.voicevox(http, config.voice.engine_path)
    at_end.callback(engine.close)
    if not await engine.ensure():
        return [Finding("VOICEVOX", False, "動いていません" if engine.command else "入っていません", _SETUP)]
    voice = Voicevox(http, config.voice, settings.home() / "data" / "voice")
    try:
        await voice.prepare()
    except VoiceError as error:
        return [Finding("VOICEVOX", False, str(error), "config.toml の [voice] を確認してください。")]
    unmade = voice.unmade(instant.fixed_phrases())
    detail = f"{await engine.version()} / {voice.name}"
    return [
        Finding("VOICEVOX", True, detail),
        Finding("定型の返事の声", not unmade, f"{unmade} 個がまだです" if unmade else "準備済み", _SETUP),
    ]


def _autostart() -> Finding:
    registered = autostart.current() == autostart.command(settings.home())
    detail = "オン" if registered else "オフ"
    return Finding(
        "自動起動", registered, detail, "オンにするなら jarvis.bat autostart on です。", needed=False
    )


def sound(config: Config) -> list[Finding]:
    """The microphone, the loudspeaker, and what turns speech into text."""
    findings = []
    try:
        from .voice.audio import check

        for what, name, kind in (
            ("マイク", config.mic.device, "input"),
            ("スピーカー", config.voice.device, "output"),
        ):
            try:
                findings.append(Finding(what, True, check(name, kind)))
            except AudioError as error:
                findings.append(Finding(what, False, f"使えません: {error}", _SOUND))
    except OSError as error:
        findings.append(Finding("マイクとスピーカー", False, str(error)))
    try:
        from .voice.stt import ReazonSpeech

        if not downloads.missing_speech_models():
            ReazonSpeech(downloads.folder(), config.mic.threads)
            findings.append(Finding("音声認識", True, "動きます"))
    except (ImportError, RuntimeError) as error:
        findings.append(Finding("音声認識", False, str(error), _VC_RUNTIME))
    return findings
