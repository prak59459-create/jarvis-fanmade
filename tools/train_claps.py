"""Trains the small neural net that tells the clap of a hand from other sudden sounds (voice/claps.npz).

    uv run --with scikit-learn --with soundfile tools/train_claps.py CLAPS OTHER

CLAPS has one folder per person with recordings of single claps, OTHER holds
recordings of everything else: household sounds, music, speech. All of them
are WAV files with 16,000 samples per second. docs/phase3.md says which
recordings the net in this repository was made from.
"""

import argparse
import functools
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile
from sklearn.neural_network import MLPClassifier

from jarvis.voice import claps
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, Samples, resample

EXAMPLES = 24000
HIDDEN = 64
WEIGHTS = Path(claps.__file__).with_suffix(".npz")


class Collector(claps.ClapDetector):
    """Keeps the pictures of all sudden sounds instead of judging them."""

    def __init__(self) -> None:
        super().__init__(weakest=0)
        self.found: list[tuple[int, float, Samples]] = []

    def _judge(self, sound: claps.Sudden) -> None:
        super()._judge(sound)
        self.found.append((sound.slot, sound.level, sound.look))
        sound.score = -99.0


def sudden_sounds(sound: Samples) -> list[tuple[int, float, Samples]]:
    """When something sudden happens in a recording, how loud it is and what it looks like."""
    collector = Collector()
    for at in range(0, len(sound) - MIC_BLOCK + 1, MIC_BLOCK):
        collector.feed(sound[at : at + MIC_BLOCK])
    return collector.found


def read(file: Path) -> Samples:
    sound, rate = soundfile.read(file, dtype="float32")
    assert rate == MIC_RATE, f"{file} has {rate} samples per second"
    return sound if sound.ndim == 1 else sound.mean(axis=1)


def in_a_room(sound: Samples, rng: np.random.Generator) -> Samples:
    """What the sound is like in a made-up room: a few early echoes and a tail that dies away."""
    seconds = rng.uniform(0.15, 0.8)
    time = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    tail = rng.normal(0, 1, len(time)) * np.exp(-6.9 * time / seconds)
    tail[: int(rng.uniform(0.001, 0.006) * MIC_RATE)] = 0
    tail *= 10 ** (rng.uniform(-14, 6) / 20) / np.sqrt(np.square(tail).sum())
    tail[0] = 1
    for _ in range(6):
        tail[int(rng.uniform(0.001, 0.02) * MIC_RATE)] += rng.uniform(-0.5, 0.5)
    size = len(sound) + len(tail)
    return np.fft.irfft(np.fft.rfft(sound, size) * np.fft.rfft(tail, size), size)[: len(sound)]


def by_a_microphone(sound: Samples, rng: np.random.Generator) -> Samples:
    """Cheap microphones lose the lowest and the highest sounds."""
    frequency = np.fft.rfftfreq(len(sound), 1 / MIC_RATE)
    low, high = rng.uniform(40, 250), rng.uniform(4000, 9000)
    loss = 1 / np.sqrt((1 + (low / np.maximum(frequency, 1)) ** 2) * (1 + (frequency / high) ** 2))
    return np.fft.irfft(np.fft.rfft(sound) * loss, len(sound))


def part_of(recordings: list[Path], length: int, rng: np.random.Generator) -> Samples:
    """A piece of a random recording, with an average level of 0 dB."""
    sound = read(recordings[rng.integers(len(recordings))])
    start = rng.integers(max(1, len(sound) - length))
    piece = np.resize(sound[start : start + length], length)
    return piece / (np.sqrt(np.square(piece).mean()) + 1e-6)


def of_claps(people: list[Path], other: list[Path], count: int, seed: int) -> list[Samples]:
    """Pictures of claps by these people in many rooms, near and far, with and without other sounds."""
    rng = np.random.default_rng(seed)
    pictures: list[Samples] = []
    begin = MIC_RATE // 2
    while len(pictures) < count:
        files = sorted(people[rng.integers(len(people))].glob("*.wav"))
        clap = read(files[rng.integers(len(files))])
        # Bigger and smaller hands: slower is lower and longer.
        clap = resample(clap, MIC_RATE, int(MIC_RATE * rng.uniform(0.75, 1.35)))[: MIC_RATE // 2]
        sound = np.zeros(MIC_RATE + MIC_RATE // 4, np.float32)
        sound[begin : begin + len(clap)] = clap
        if rng.random() < 0.85:
            sound = in_a_room(sound, rng)
        if rng.random() < 0.7:
            sound = by_a_microphone(sound, rng)
        # Some are so loud that the microphone can't follow.
        loud = 10 ** (rng.uniform(-26, 6) / 20)
        sound = np.clip(sound / np.abs(sound).max() * loud, -1, 1)
        sound += rng.normal(0, 10 ** (rng.uniform(-75, -52) / 20), len(sound))
        if rng.random() < 0.75:
            behind = 10 ** (-rng.uniform(16, 45) / 20)
            sound += part_of(other, len(sound), rng) * min(loud, 1) * behind
        near = [
            (level, look)
            for slot, level, look in sudden_sounds(sound.astype(np.float32))
            if -0.03 < slot / 250 - begin / MIC_RATE < 0.08
        ]
        if near:
            pictures.append(max(near, key=lambda found: found[0])[1])
    return pictures


def of_other(files: list[Path], other: list[Path], seed: int) -> list[Samples]:
    """Pictures of all other sudden sounds: as they are, in a room, and together with something else."""
    rng = np.random.default_rng(seed)
    pictures: list[Samples] = []
    for file in files:
        sound = read(file)[: 15 * MIC_RATE]
        if len(sound) < MIC_BLOCK or not sound.any():
            continue
        room = by_a_microphone(in_a_room(sound, rng), rng)
        level = np.sqrt(np.square(sound).mean())
        both = sound + part_of(other, len(sound), rng) * level * 10 ** (rng.uniform(-20, 5) / 20)
        for version in (sound, room, both):
            pictures += [look for _, _, look in sudden_sounds(np.clip(version, -1, 1).astype(np.float32))]
    return pictures


def parts[T](whole: list[T], number: int) -> list[list[T]]:
    return [whole[at::number] for at in range(number)]


def train(people: list[Path], other: list[Path], pool: ProcessPoolExecutor, seed: int) -> MLPClassifier:
    share = functools.partial(of_claps, people, other, EXAMPLES // 16)
    yes = [look for some in pool.map(share, range(seed, seed + 16)) for look in some]
    no = [look for some in pool.map(of_other, parts(other, 64), [other] * 64, range(64)) for look in some]
    print(f"{len(yes)} claps by {len(people)} people, {len(no)} other sudden sounds", flush=True)
    net = MLPClassifier(
        (HIDDEN,),
        alpha=0.3,
        batch_size=512,
        learning_rate_init=2e-3,
        early_stopping=True,
        random_state=seed,
    )
    net.fit(np.array(yes + no), np.array([1] * len(yes) + [0] * len(no)))
    return net


def score(net: MLPClassifier, pictures: list[Samples]) -> Samples:
    chance = net.predict_proba(np.array(pictures))
    return np.log(chance[:, 1] + 1e-9) - np.log(chance[:, 0] + 1e-9)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("claps", type=Path)
    parser.add_argument("other", type=Path)
    parser.add_argument("--save", type=Path, default=WEIGHTS)
    parser.add_argument(
        "--without", type=int, help="leave this quarter of the people and sounds out, and test with it"
    )
    options = parser.parse_args()
    people = sorted(folder for folder in options.claps.iterdir() if folder.is_dir())
    other = sorted(options.other.rglob("*.wav"))
    random.Random(1).shuffle(people)
    random.Random(1).shuffle(other)
    with ProcessPoolExecutor() as pool:
        if options.without is not None:
            unknown, new = parts(people, 4)[options.without], parts(other, 4)[options.without]
            net = train([p for p in people if p not in unknown], sorted({*other} - {*new}), pool, seed=1)
            claps_of_others = score(net, of_claps(unknown, new, 1000, seed=99))
            sounds = score(
                net,
                [look for some in pool.map(of_other, parts(new, 16), [new] * 16, range(16)) for look in some],
            )
            for limit in (-2, -1, 0, 1, 2):
                print(
                    f"above {limit}: {np.mean(claps_of_others > limit):.1%} of the claps of people it does not know,"
                    f" {np.mean(sounds > limit):.2%} of the other sounds"
                )
        else:
            net = train(people, other, pool, seed=1)
    (first, second), (bend, last) = net.coefs_, net.intercepts_
    weights = {"first": first, "bend": bend, "second": second, "last": last}
    np.savez_compressed(options.save, **{name: w.astype(np.float16) for name, w in weights.items()})
    print("saved", options.save)


if __name__ == "__main__":
    main()
