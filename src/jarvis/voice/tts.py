"""Speech output: VOICEVOX, or anything that answers like the VOICEVOX engine (AivisSpeech does)."""

import asyncio
import hashlib
import io
import json
import logging
import wave
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from ..config import VoiceConfig
from .sound import SPEAKER_RATE, Samples

log = logging.getLogger(__name__)

# Seconds of silence around a sentence. VOICEVOX adds 0.1 s in front, which would only be waiting.
_BEFORE, _AFTER = 0.02, 0.2
_KEEP = 200
# How long a sentence may take, and how long it may take to load the voice. That is for a slow computer that has
# something else to do.
_LIMIT, _LOADING = 30.0, 120.0
# If the engine has ended, it is on its way up again. A sentence can wait for so long.
_COMES_BACK = 20.0


class VoiceError(Exception):
    """No speech could be made."""


class VoiceGone(VoiceError):
    """The engine does not answer. It may come back."""


async def _stays_away(within: float) -> bool:
    return False


class Voicevox:
    """Makes speech from text, and keeps what it made.

    Fixed phrases are kept on disk too, so that they are ready at once the
    next time JARVIS starts.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        config: VoiceConfig,
        cache: Path,
        back: Callable[[float], Awaitable[bool]] = _stays_away,
    ) -> None:
        """`back`: waits for so many seconds at most until the engine answers again, and says whether it does."""
        self.name = f"{config.speaker}（{config.style}）"
        self._http = http
        self._config = config
        self._cache = cache
        self._back = back
        # It was waited for in vain. The next sentences don't wait as well.
        self._gone = False
        self._style: int | None = None
        self._version = ""
        self._made: OrderedDict[str, Samples] = OrderedDict()
        self._one_at_a_time = asyncio.Lock()

    async def prepare(self) -> None:
        """Finds the configured voice and has the engine load it."""
        self._gone = False
        self._version = str((await self._get("/version")).json())
        self._style = _find_style((await self._get("/speakers")).json(), self._config)
        await self._post("/initialize_speaker", {"skip_reinit": "true"}, limit=_LOADING)

    async def synthesize(self, text: str) -> Samples:
        key = self._key(text)
        if (made := self._made.get(key)) is not None:
            self._made.move_to_end(key)
            return made
        async with self._one_at_a_time:
            try:
                samples = await self._make(text)
            except VoiceGone:
                if self._gone or not await self._back(_COMES_BACK):
                    self._gone = True
                    raise
                samples = await self._make(text)
            self._gone = False
        self._remember(key, samples)
        return samples

    def unmade(self, phrases: Iterable[str]) -> int:
        """How many of these phrases are not on disk yet."""
        return sum(not self._file(text).exists() for text in phrases)

    async def preload(self, phrases: Iterable[str], on_made: Callable[[int], None] = lambda n: None) -> None:
        """Makes sure that these phrases can be said with no wait."""
        self._cache.mkdir(parents=True, exist_ok=True)
        for count, text in enumerate(phrases, 1):
            key, file = self._key(text), self._file(text)
            try:
                self._made[key] = read_wav(file.read_bytes())
            except (OSError, VoiceError):
                samples = await self.synthesize(text)
                # Written under another name first: a half-written file must never be found.
                unfinished = file.with_suffix(".part")
                unfinished.write_bytes(_wav(samples))
                unfinished.replace(file)
            on_made(count)

    async def _make(self, text: str) -> Samples:
        query: dict[str, Any] = (await self._post("/audio_query", {"text": text})).json()
        query |= {
            "speedScale": self._config.speed,
            "pitchScale": self._config.pitch,
            "intonationScale": self._config.intonation,
            "volumeScale": self._config.volume,
            "prePhonemeLength": _BEFORE,
            "postPhonemeLength": _AFTER,
            "outputSamplingRate": SPEAKER_RATE,
            "outputStereo": False,
        }
        return read_wav((await self._post("/synthesis", {}, query)).content)

    def _remember(self, key: str, samples: Samples) -> None:
        self._made[key] = samples
        while len(self._made) > _KEEP:
            self._made.popitem(last=False)

    def _key(self, text: str) -> str:
        c = self._config
        voice = [self._version, self._style, c.speed, c.pitch, c.intonation, c.volume, _BEFORE, _AFTER, text]
        return hashlib.sha256(json.dumps(voice, ensure_ascii=False).encode()).hexdigest()[:32]

    def _file(self, text: str) -> Path:
        return self._cache / f"{self._key(text)}.wav"

    async def _get(self, path: str) -> httpx.Response:
        return await self._ask("GET", path)

    async def _post(
        self, path: str, params: dict[str, str], body: Any = None, limit: float = _LIMIT
    ) -> httpx.Response:
        params = {"speaker": str(self._style), **params}
        return await self._ask("POST", path, limit, params=params, json=body)

    async def _ask(self, method: str, path: str, limit: float = _LIMIT, **details: Any) -> httpx.Response:
        try:
            answer = await self._http.request(method, path, timeout=limit, **details)
        except httpx.HTTPError as error:
            raise VoiceGone(f"{path}: {type(error).__name__}: {error}") from error
        if answer.is_error:
            # Its address would tell what was to be said.
            raise VoiceError(f"{path}: {answer.status_code} {answer.text[:100]}")
        return answer


async def voices(http: httpx.AsyncClient) -> dict[str, dict[str, int]]:
    """Everybody who can speak, and the number of each of their styles."""
    try:
        answer = await http.get("/speakers", timeout=10)
        answer.raise_for_status()
        return _styles(answer.json())
    except (httpx.HTTPError, ValueError) as error:
        raise VoiceError(f"/speakers: {type(error).__name__}: {error}") from error


def _styles(speakers: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    # Styles for singing are listed too, but can't read text.
    return {
        speaker["name"]: {
            s["name"]: int(s["id"]) for s in speaker["styles"] if "talk" in s.get("type", "talk")
        }
        for speaker in speakers
    }


def _find_style(speakers: list[dict[str, Any]], config: VoiceConfig) -> int:
    known = _styles(speakers)
    if config.speaker not in known:
        raise VoiceError(f"「{config.speaker}」という声はありません（{'、'.join(known)}）")
    styles = known[config.speaker]
    if config.style not in styles:
        raise VoiceError(f"{config.speaker} に「{config.style}」はありません（{'、'.join(styles)}）")
    return styles[config.style]


def read_wav(file: bytes) -> Samples:
    """The sound in a WAV file that the engine has made."""
    try:
        with wave.open(io.BytesIO(file)) as sound:
            if sound.getsampwidth() != 2 or sound.getframerate() != SPEAKER_RATE:
                raise VoiceError("the engine sent sound in a format that was not asked for")
            samples = np.frombuffer(sound.readframes(sound.getnframes()), np.int16)
            samples = samples.reshape(-1, sound.getnchannels())[:, 0]
    except (wave.Error, EOFError) as error:
        raise VoiceError(f"not a WAV file: {error}") from error
    return samples.astype(np.float32) / np.float32(32768)


def _wav(samples: Samples) -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(SPEAKER_RATE)
        sound.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return file.getvalue()
