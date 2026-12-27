"""`jarvis mic`: tries out with the user whether JARVIS hears them, and says what to do if it does not."""

import asyncio
import statistics
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing, suppress

import numpy as np

from . import config as settings
from . import downloads
from .config import Config, MicConfig
from .core import name
from .core.name import NAME
from .doctor import sound
from .tell import Finding, OnTerminal, Teller
from .voice.reference import Reference
from .voice.sound import MIC_BLOCK, MIC_RATE, SPEAKER_RATE, AudioError, Highpass, Samples, loudness
from .voice.stt import ReazonSpeech, Transcript
from .voice.tts import read_wav
from .voice.vad import Ended, Endpointer, SileroVad

_TIMES = 3
# How long the user may take for each task, in seconds.
_PATIENCE = 30.0
# A microphone that is switched off gives nothing at all, not even noise. But so do those that take all the
# noise away, until somebody talks.
_DEAD = 10.0
_SILENT = -90.0
_NOISY = -45.0
_LOUD_ENOUGH = 12.0
_SETUP = "「準備と点検」（setup.bat）で作ってください。"


async def try_out(config: Config, tell: Teller | None = None) -> bool:
    """Goes through it step by step; True if everything works."""
    tell = tell or OnTerminal()
    findings, speech = sound(config), config.folders.speech
    tell.show(findings)
    if not all(f.ok for f in findings) or downloads.missing_speech_models(speech):
        return False
    from .voice.audio import Loudspeaker, Microphone

    own_voice = Reference()
    microphone = Microphone(config.mic.device, lambda text: tell.say(f"[!] {text}"), own_voice)
    loudspeaker = Loudspeaker(config.voice.device, own_voice)
    stt = await asyncio.to_thread(ReazonSpeech, speech, config.mic.threads)
    vad = SileroVad(speech / downloads.VAD.name, config.mic.sensitivity)
    try:
        async with aclosing(microphone.frames()) as frames:
            trial = Trial(config.mic, frames, stt.transcribe, vad, tell)
            for step in (trial.silence, trial.name, trial.claps):
                findings.append(await step())
                tell.show(findings[-1:])
                if trial.deaf:
                    return False
            findings.append(await trial.own_voice(loudspeaker.play, own_voice.move))
            tell.show(findings[-1:])
    finally:
        loudspeaker.close()
    well = all(f.ok for f in findings if f.needed)
    tell.say(f"\n{'よく聞こえています。' if well else '→ のところを直して、もう一度試してください。'}")
    return well


class Trial:
    """Asks the user to do something, and tells how it came across."""

    def __init__(
        self,
        config: MicConfig,
        frames: AsyncGenerator[tuple[Samples, Samples]],
        transcribe: Callable[[Samples], Transcript],
        is_speech: Callable[[Samples], bool],
        tell: Teller,
    ) -> None:
        self._tell = tell
        self._config = config
        self._frames = frames
        self._transcribe = transcribe
        self._is_speech = is_speech
        self._highpass = Highpass()
        self._quiet = _SILENT
        self.deaf = False

    async def silence(self) -> Finding:
        self._tell.ask("3 秒間、静かにしていてください")
        levels = [self._level(near) async for near, _ in self._listen(3)]
        self._quiet = max(_SILENT, statistics.median(levels))
        return Finding(
            "まわりの音",
            self._quiet < _NOISY,
            f"{self._quiet:.0f} dB" if self._quiet > _SILENT else "無音",
            "雑音が大きめです。マイクを口に近づけるか、音の出るものから離してください。",
        )

    async def name(self) -> Finding:
        self._tell.ask(f"いつもの場所から「{NAME}」と {_TIMES} 回、間をあけて呼んでください")
        ears = Endpointer(self._is_speech, end_silence=self._config.end_silence)
        levels: list[float] = []
        self.deaf = True
        waited = 0.0
        async for near, _ in self._listen(_PATIENCE):
            waited += MIC_BLOCK / MIC_RATE
            self.deaf = self.deaf and not near.any()
            if self.deaf and waited > _DEAD:
                return Finding(
                    "呼びかけ",
                    False,
                    "マイクから何も届きません",
                    "マイクのミュートと、Windows の「設定 → プライバシー → マイク」を確認してください。",
                )
            signal = ears.feed(near)
            if not isinstance(signal, Ended):
                continue
            text = (await asyncio.to_thread(self._transcribe, signal.sound)).text
            pieces = [signal.sound[at : at + MIC_BLOCK] for at in range(0, len(signal.sound), MIC_BLOCK)]
            level = float(np.quantile([self._level(piece) for piece in pieces], 0.8))
            self._tell.say(f"     「{text}」 {level:.0f} dB")
            if name.request(text) is not None:
                levels.append(level)
                if len(levels) == _TIMES:
                    break
        louder = statistics.median(levels) - self._quiet if levels else 0.0
        return Finding(
            "呼びかけ",
            len(levels) == _TIMES and louder > _LOUD_ENOUGH,
            f"{len(levels)} 回聞き取れました"
            + (f"（まわりの音より {louder:.0f} dB 大きい声）" if levels else ""),
            "マイクを近づけるか、Windows のサウンド設定でマイクの音量を上げてください。",
        )

    async def claps(self) -> Finding:
        from .voice.claps import ClapDetector

        what = "拍手"
        if not self._config.claps:
            return Finding(what, False, "設定でオフになっています", needed=False)
        self._tell.ask(f"手を 2 回続けてたたいてください。これを {_TIMES} 回お願いします")
        detector = ClapDetector(self._config.clap_level)
        count = 0
        async for near, _ in self._listen(_PATIENCE):
            if detector.feed(near):
                count += 1
                self._tell.say(f"     {count} 回目")
                if count == _TIMES:
                    break
        return Finding(
            what,
            count == _TIMES,
            f"{count} 回聞き取れました",
            "0.3〜0.5 秒の間をあけて、同じ強さで 2 回だけたたいてください。",
            # The name does the same.
            needed=False,
        )

    async def own_voice(
        self, play: Callable[[Samples], Awaitable[None]], on_late: Callable[[int], None]
    ) -> Finding:
        """How well JARVIS can take its own voice out of what it hears."""
        from .voice.echo import EchoCanceller

        what = "JARVIS の声の打ち消し"
        files = sorted(
            (settings.home() / "data" / "voice").glob("*.wav"), key=lambda file: file.stat().st_size
        )
        if not files:
            return Finding(what, False, "声のデータがまだありません", _SETUP, needed=False)
        voice = np.concatenate([read_wav(file.read_bytes()) for file in files[-6:]])
        self._tell.ask("JARVIS の声を流します。静かにしていてください")
        echo = EchoCanceller(on_late)
        levels: list[float] = []
        mistaken: list[bool] = []
        reduction = 0.0
        playing = asyncio.ensure_future(play(voice))
        try:
            async for near, far in self._listen(len(voice) / SPEAKER_RATE + 1):
                _, left = echo(near, far)
                heard = self._is_speech(left)
                if far.any():
                    levels.append(self._level(near))
                    mistaken.append(heard)
                    reduction = echo.reduction
                if playing.done():
                    await playing
                    break
        except AudioError as error:
            return Finding(what, False, str(error), "Windows のサウンド設定を確認してください。")
        finally:
            playing.cancel()
            with suppress(asyncio.CancelledError, AudioError):
                await playing
        if not levels or np.quantile(levels, 0.8) < self._quiet + 6:
            return Finding(what, True, "JARVIS の声はマイクに入っていません")
        # At first it has to get to know the room.
        share = float(np.mean(mistaken[len(mistaken) // 3 :]))
        return Finding(
            what,
            share < 0.1,
            f"{reduction:.0f} dB 小さくできました（人の声と間違えた割合 {share:.0%}）",
            "スピーカーの音量を下げるか、マイクから離してください。ヘッドホンなら問題ありません。",
        )

    async def _listen(self, seconds: float) -> AsyncGenerator[tuple[Samples, Samples]]:
        for _ in range(round(seconds * MIC_RATE / MIC_BLOCK)):
            yield await anext(self._frames)

    def _level(self, block: Samples) -> float:
        return loudness(self._highpass(block))
