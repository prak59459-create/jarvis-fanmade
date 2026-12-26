"""Speech recognition: ReazonSpeech k2 v2, a Japanese model that is fast enough on the CPU."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sherpa_onnx

from ..core.name import NAME
from .sound import MIC_RATE, Samples

# The model was trained on clips with silence around them and drops words at bare edges.
_EDGE = np.zeros(int(MIC_RATE * 0.5), np.float32)
# How strongly the name of JARVIS, which is no Japanese word, is expected. More does not find it more often.
_EXPECTED = 4.0


# It hears the whole sound before it writes, and places a letter a little before it was said.
_EARLY = 0.18


@dataclass(frozen=True)
class Transcript:
    text: str
    # For each letter, by when it had been said, in seconds from the beginning of the sound.
    times: tuple[float, ...] = ()


class ReazonSpeech:
    def __init__(self, folder: Path, threads: int) -> None:
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder-epoch-99-avg-1.int8.onnx"),
            decoder=str(folder / "decoder-epoch-99-avg-1.int8.onnx"),
            joiner=str(folder / "joiner-epoch-99-avg-1.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            num_threads=threads,
            decoding_method="modified_beam_search",
            modeling_unit="cjkchar",
            hotwords_score=_EXPECTED,
        )

    def transcribe(self, sound: Samples) -> Transcript:
        stream = self._recognizer.create_stream(hotwords=NAME)
        stream.accept_waveform(MIC_RATE, np.concatenate([_EDGE, sound, _EDGE]))
        self._recognizer.decode_stream(stream)
        result = stream.result
        letters = [
            (letter, max(0.0, time - len(_EDGE) / MIC_RATE + _EARLY))
            for token, time in zip(result.tokens, result.timestamps, strict=True)
            for letter in token
        ]
        text = "".join(letter for letter, _ in letters)
        if text != result.text:
            # The tokens don't add up to the text; then only the text can be trusted.
            return Transcript(result.text.strip())
        return Transcript(text, tuple(time for _, time in letters))
