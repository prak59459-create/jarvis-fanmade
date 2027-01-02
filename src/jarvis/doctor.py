"""`jarvis doctor`: goes through everything JARVIS needs and says what is missing."""

import asyncio
import platform
import sqlite3
import sys
from contextlib import AsyncExitStack, closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import autostart, downloads, firewall, guard, health, services, speed, store, system, team
from . import config as settings
from .backup import copies
from .config import Config
from .core import instant
from .core.cloud import Provider, check_key, internet, models_of
from .core.model import ModelError
from .core.ollama import client
from .tell import Finding, OnTerminal, Teller
from .voice.sound import AudioError
from .voice.tts import VoiceError, Voicevox

_SETUP = "「準備と点検」（setup.bat）で入れてください。"
_SOUND = "Windows のサウンド設定を確認してください。なくても、文字だけで使えます。"
# Who has to wait longer than this, in seconds, does not feel that somebody answers.
_SLOW_REPLY, _SLOW_ANSWER = 2.5, 20.0
_VC_RUNTIME = "https://aka.ms/vs/17/release/vc_redist.x64.exe を入れてください。"


async def doctor(config: Config, tell: Teller | None = None) -> bool:
    """Tells how everything is; True if JARVIS can do all it should."""
    tell = tell or OnTerminal()
    findings = [_computer(), _gpu(), _speech_models(config)]
    tell.show(findings)
    async with AsyncExitStack() as at_end:
        for check in (_ollama(at_end, config), _cloud(config), _voicevox(at_end, config)):
            found = await check
            tell.show(found)
            findings += found
    tell.show([_autostart(), *_ipad(config), stability(), endurance(), quickness()])
    found = memory(config)
    tell.show(found)
    findings += found
    found = sound(config)
    tell.show(found)
    findings += found
    missing = [f for f in findings if f.needed and not f.ok]
    tell.say("\n足りないものがあります。" if missing else "\nすべてそろっています。")
    return not missing


def _computer() -> Finding:
    detail = f"{system.summary()} / Python {platform.python_version()}"
    return Finding("パソコン", sys.maxsize > 2**32, detail, "64 ビット版の Windows が必要です。")


def _gpu() -> Finding:
    found = system.gpu()
    if not found:
        return Finding("GPU", False, "NVIDIA の GPU が見つかりません（本格処理が遅くなります）", needed=False)
    return Finding("GPU", True, f"{found.name} / VRAM {found.total} MiB / ドライバ {found.driver}")


def _speech_models(config: Config) -> Finding:
    folder = config.folders.speech
    missing = downloads.missing_speech_models(folder)
    detail = f"{len(missing)} 個のファイルが足りません" if missing else str(folder)
    return Finding("音声認識のモデル", not missing, detail, _SETUP)


async def _ollama(at_end: AsyncExitStack[Any], config: Config) -> list[Finding]:
    http = await at_end.enter_async_context(client(config.ollama_url))
    server = services.ollama(http, config)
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
    if server.started:
        findings.append(Finding("AI モデルの置き場所", True, str(config.folders.usual_models)))
    return findings


async def _cloud(config: Config) -> list[Finding]:
    async def look(provider: Provider, key: str | None) -> Finding:
        what = f"クラウド: {provider.name}"
        advice = "使うなら、設定の「クラウド」でAPIキーを登録してください。"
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
    engine = services.voicevox(http, config)
    at_end.callback(engine.close)
    if not await engine.ensure():
        return [Finding("VOICEVOX", False, "動いていません" if engine.command else "入っていません", _SETUP)]
    voice = Voicevox(http, config.voice, settings.home() / "data" / "voice")
    try:
        await voice.prepare()
    except VoiceError as error:
        return [Finding("VOICEVOX", False, str(error), "設定の「声」を確認してください。")]
    unmade = voice.unmade(instant.fixed_phrases())
    detail = f"{await engine.version()} / {voice.name}"
    return [
        Finding("VOICEVOX", True, detail),
        Finding("定型の返事の声", not unmade, f"{unmade} 個がまだです" if unmade else "準備済み", _SETUP),
    ]


def _autostart() -> Finding:
    registered = autostart.is_on(settings.home())
    detail = "オン" if registered else "オフ"
    return Finding(
        "自動起動", registered, detail, "オンにするなら、設定の「全般」で選んでください。", needed=False
    )


def _ipad(config: Config) -> list[Finding]:
    if not config.ipad.use:
        return []
    port = config.ipad.port
    let_in = firewall.is_open(port)
    detail = (
        f"ポート {port} で待ちます" if let_in else f"ポート {port} をファイアウォールが止めるかもしれません"
    )
    advice = "つながらないなら、メニューの「iPad をつなぐ…」で許可してください。"
    return [Finding("iPad の画面", let_in, detail, advice, needed=False)]


def stability() -> Finding:
    """How often JARVIS has crashed or hung in the last days."""
    a_week_ago = datetime.now() - timedelta(days=7)
    lately = [at for at in guard.falls(settings.home() / "data" / "logs" / "crash.log") if at > a_week_ago]
    detail = "この 7 日間はありません"
    if lately:
        last = lately[-1]
        detail = f"この 7 日間で {len(lately)} 回（最後は {last.month}月{last.day}日 {last:%H:%M}）"
    advice = "data\\logs の crash.log と jarvis.log に手がかりがあります。"
    return Finding("急な停止", not lately, detail, advice, needed=False)


def endurance() -> Finding:
    """For how long JARVIS has been able to run, and whether it needs more and more memory."""
    what = "続けて動かしたとき"
    run = health.longest_run()
    if not run:
        return Finding(what, True, "6 時間以上続けて動かすと分かります", needed=False)
    detail = f"この 7 日間で最長 {run.hours:.0f} 時間。メモリは {run.before:,} → {run.after:,} MiB"
    advice = (
        "JARVIS を起動し直すと減ります。続くなら、data\\logs の health.csv で、いつ増えたかを見てください。"
    )
    return Finding(what, not run.grows, detail, advice, needed=False)


def quickness() -> Finding:
    """How long the user has had to wait for JARVIS in the last days."""
    what = "返事の速さ"
    usual = speed.usual()
    if not usual:
        return Finding(what, True, "何度か話しかけると分かります", needed=False)
    how = "声で" if usual.by_voice else "文字で"
    detail = f"最初の返事まで {usual.first:.1f} 秒"
    if usual.answer is not None:
        detail += f"、本格的な答えまで {usual.answer:.1f} 秒"
    detail += f"（この 7 日間に{how}頼んだ {usual.count} 回の中央値）"
    if usual.start is not None:
        detail += f"、起動に {usual.start:.0f} 秒"
    if usual.first > _SLOW_REPLY:
        advice = "CPU を使うほかのプログラムを閉じてください。どこが遅いかは、jarvis.bat bench で分かります。"
        return Finding(what, False, detail, advice, needed=False)
    advice = (
        "「答える AI」でクラウドの AI を選ぶか、jarvis.bat compare --download で、"
        "このパソコンに合うモデルを選んでください。"
    )
    return Finding(what, (usual.answer or 0.0) <= _SLOW_ANSWER, detail, advice, needed=False)


def memory(config: Config) -> list[Finding]:
    """Whether what JARVIS keeps in mind can be read, and whether there are copies of it."""
    file = settings.home() / "data" / "jarvis.db"
    if not file.exists():
        # JARVIS has never run.
        return []
    try:
        with closing(sqlite3.connect(file)) as there:
            store.check(there)
        findings = [Finding("記憶のファイル", True, f"異常なし（{copies.how_big(file.stat().st_size)}）")]
    except (sqlite3.Error, store.Broken) as error:
        damaged = isinstance(error, store.Broken) or store.is_damage(error)
        detail = "傷んでいます" if damaged else f"開けません: {error}"
        findings = [Finding("記憶のファイル", False, detail, "JARVIS を起動し直すと、控えから戻します。")]
    last = copies.latest()
    detail = f"{len(copies.there_are())} 個、最後は {last.month}月{last.day}日" if last else "まだありません"
    findings.append(Finding("控え", last is not None, detail, "「控えと引っ越し」で作れます。", needed=False))
    if config.backup.also:
        there_is = Path(config.backup.also).is_dir()
        detail = config.backup.also if there_is else f"{config.backup.also} が見つかりません"
        advice = "ドライブがつながっているか、確かめてください。"
        findings.append(Finding("控えのほかの場所", there_is, detail, advice, needed=False))
    return findings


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

        folder = config.folders.speech
        if not downloads.missing_speech_models(folder):
            ReazonSpeech(folder, config.mic.threads)
            findings.append(Finding("音声認識", True, "動きます"))
    except (ImportError, RuntimeError) as error:
        findings.append(Finding("音声認識", False, str(error), _VC_RUNTIME))
    return findings
