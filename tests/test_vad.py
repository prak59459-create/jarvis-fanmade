import numpy as np
import pytest

from jarvis.voice.sound import MIC_BLOCK, MIC_RATE
from jarvis.voice.vad import Began, Ended, Endpointer, Levels, Paused, Resumed, Signal

LOUD = np.ones(MIC_BLOCK, np.float32)
QUIET = np.zeros(MIC_BLOCK, np.float32)


def make(**options: float) -> Endpointer:
    return Endpointer(lambda block: bool(block[0]), **{"end_silence": 0.6, **options})


def feed(ears: Endpointer, *sounds: tuple[float, bool]) -> list[tuple[float, Signal]]:
    """Plays seconds of sound and silence; gives the signals and when they came."""
    signals, blocks = [], 0
    for seconds, loud in sounds:
        for _ in range(round(seconds * MIC_RATE / MIC_BLOCK)):
            blocks += 1
            if signal := ears.feed(LOUD if loud else QUIET):
                signals.append((blocks * MIC_BLOCK / MIC_RATE, signal))
    return signals


def kinds(signals: list[tuple[float, Signal]]) -> list[type]:
    return [type(signal) for _, signal in signals]


def test_one_utterance() -> None:
    signals = feed(make(), (1, False), (2, True), (1, False))
    assert kinds(signals) == [Began, Paused, Ended]
    ended_at, ended = signals[-1]
    assert isinstance(ended, Ended)
    assert ended_at == pytest.approx(3 + ended.silence - 0.1, abs=0.1)
    # What came just before the first loud block is part of it.
    assert len(ended.sound) / MIC_RATE == pytest.approx(0.5 + 2 + 0.5, abs=0.1)


def test_a_short_pause_does_not_end_it() -> None:
    signals = feed(make(), (1, True), (0.4, False), (1, True), (1, False))
    assert kinds(signals) == [Began, Paused, Resumed, Paused, Ended]
    paused, ended = signals[1][1], signals[-1][1]
    assert isinstance(paused, Paused)
    assert isinstance(ended, Ended)
    assert len(ended.sound) > len(paused.sound) * 1.8


def test_wait_longer() -> None:
    ears = make()
    assert kinds(feed(ears, (1, True), (0.3, False))) == [Began, Paused]
    ears.wait_longer(1.4)
    assert kinds(feed(ears, (0.8, False))) == []
    assert kinds(feed(ears, (0.5, False))) == [Ended]
    # That was for this utterance only.
    assert kinds(feed(ears, (1, True), (0.7, False))) == [Began, Paused, Ended]


def test_going_on_takes_the_extra_patience_back() -> None:
    ears = make()
    feed(ears, (1, True), (0.3, False))
    ears.wait_longer(1.4)
    assert kinds(feed(ears, (0.5, True), (0.7, False))) == [Resumed, Paused, Ended]


def test_endless_sound_is_cut() -> None:
    assert kinds(feed(make(longest=5), (11, True))) == [Began, Ended, Began, Ended, Began]


def test_silence_says_nothing() -> None:
    ears = make()
    assert feed(ears, (3, False)) == []
    assert not ears.in_speech


def test_reset_forgets() -> None:
    ears = make()
    feed(ears, (1, True))
    assert ears.in_speech
    ears.reset()
    assert not ears.in_speech
    assert feed(ears, (1, False)) == []


def test_a_complete_sentence_needs_no_silence() -> None:
    ears = make()
    assert kinds(feed(ears, (1, True), (0.3, False))) == [Began, Paused]
    ears.wait_no_longer()
    assert kinds(feed(ears, (0.05, False))) == [Ended]
    assert kinds(feed(ears, (1, True), (0.3, False))) == [Began, Paused]
    ears.wait_no_longer()
    # Unless the user goes on right away.
    assert kinds(feed(ears, (0.5, True), (0.7, False))) == [Resumed, Paused, Ended]


def test_only_the_end_is_kept() -> None:
    ears = make()
    feed(ears, (3, True))
    assert len(ears.last(1)) / MIC_RATE == pytest.approx(1, abs=0.05)
    ears.keep_behind_the_name(1)
    assert ears.length == pytest.approx(1, abs=0.05)
    # A second is longer than the name goes on, so there is more to it.
    assert not ears.faint


def test_nothing_more_than_the_name() -> None:
    ears = make()
    feed(ears, (3, True))
    # The recogniser was early: the name is not quite over. And then it echoes.
    ears.keep_behind_the_name(-0.2)
    feed(ears, (0.3, True))
    assert ears.faint
    [(_, paused), (_, ended)] = feed(ears, (1, False))
    assert isinstance(paused, Paused)
    assert isinstance(ended, Ended)
    assert ended.faint


def test_the_name_is_not_over_yet() -> None:
    ears = make()
    feed(ears, (3, True))
    ears.keep_behind_the_name(-0.2)
    feed(ears, (0.2, True))
    # Nothing of it is read, and the user is still talking.
    assert ears.in_speech
    assert ears.length == pytest.approx(0, abs=0.05)
    feed(ears, (1, True))
    assert ears.length == pytest.approx(1, abs=0.05)
    assert not ears.faint


def test_a_request_behind_the_name() -> None:
    ears = make()
    feed(ears, (3, True))
    ears.keep_behind_the_name(0.1)
    feed(ears, (0.3, False), (0.6, True))
    assert not ears.faint


def test_what_is_read_is_not_what_tells_speech() -> None:
    ears = make()
    ears.feed(LOUD, QUIET)
    assert not ears.in_speech
    ears.feed(QUIET, LOUD)
    assert ears.in_speech


# Who is talking


def tone(level: float, seconds: float) -> list[np.ndarray]:
    time = np.arange(int(seconds * MIC_RATE) // MIC_BLOCK * MIC_BLOCK) / MIC_RATE
    sound = np.sin(2 * np.pi * 1000 * time) * 10 ** (level / 20) * 2**0.5
    return list(sound.astype(np.float32).reshape(-1, MIC_BLOCK))


def note(levels: Levels, level: float, seconds: float, *, speech: bool = True) -> str:
    """Lets somebody talk so loud, and says what they were taken for in the end."""
    for block in tone(level, seconds):
        levels.note(block, speech)
    if levels.now >= levels.begins:
        return "user"
    return "perhaps" if levels.now >= levels.goes_on else "other"


def test_a_television_is_not_the_user() -> None:
    levels = Levels()
    assert note(levels, -45, 30) == "user"
    note(levels, -30, 1.6)
    levels.single_out(1.6)
    assert note(levels, -45, 1) == "other"
    # The user may turn away from the microphone, and gets quieter at the end of a sentence.
    assert note(levels, -34, 1) == "user"
    assert note(levels, -41, 1) == "perhaps"
    levels.welcome_everybody()
    assert note(levels, -45, 1) == "user"


def test_in_a_quiet_room_the_user_may_walk_away() -> None:
    levels = Levels()
    note(levels, -70, 10, speech=False)
    note(levels, -30, 1.6)
    levels.single_out(1.6)
    assert note(levels, -50, 1) == "user"


@pytest.mark.parametrize("before", [30, 8])
def test_the_louder_the_call_the_quieter_the_user_may_get(before: float) -> None:
    levels = Levels()
    note(levels, -50, before)
    note(levels, -26, 1.6)
    levels.single_out(1.6)
    # The last words of a long sentence are much quieter than the name in front of it.
    assert note(levels, -40, 1) == "user"
    assert note(levels, -43, 1) == "perhaps"
    assert note(levels, -50, 1) == "other"


def test_who_has_talked_before_may_call_in_a_louder_voice() -> None:
    levels = Levels()
    note(levels, -38, 8)
    note(levels, -70, 2, speech=False)
    note(levels, -30, 1.6)
    levels.single_out(1.6)
    assert note(levels, -38, 1) == "user"


def test_somebody_much_quieter_is_not_the_user() -> None:
    levels = Levels()
    note(levels, -50, 8)
    note(levels, -30, 1.6)
    levels.single_out(1.6)
    assert note(levels, -50, 1) == "other"
    assert note(levels, -38, 1) == "user"


def test_who_stands_out() -> None:
    levels = Levels()
    note(levels, -45, 1.6)
    assert not levels.stands_out(1.6)
    note(levels, -45, 5)
    assert not levels.stands_out(1.6)
    note(levels, -37, 1.6)
    assert levels.stands_out(1.6)


def test_somebody_as_loud_as_the_television_is_still_heard() -> None:
    levels = Levels()
    note(levels, -32, 30)
    note(levels, -30, 1.6)
    levels.single_out(1.6)
    assert note(levels, -33, 1) == "user"


def test_after_claps_the_user_is_louder_than_the_television() -> None:
    levels = Levels()
    note(levels, -45, 30)
    levels.single_out()
    assert note(levels, -45, 5) == "other"
    assert note(levels, -35, 1) == "user"
    # Now that the user is known, the television stays out.
    assert note(levels, -45, 10) == "other"


def test_after_claps_somebody_who_is_not_louder_is_heard_after_a_while() -> None:
    levels = Levels()
    note(levels, -35, 30)
    levels.single_out()
    assert note(levels, -35, 1) == "other"
    assert note(levels, -35, 6) == "user"


def test_who_has_talked_before_they_clap_is_heard_at_once() -> None:
    levels = Levels()
    note(levels, -35, 12)
    levels.single_out()
    assert note(levels, -35, 1) == "user"


def test_a_television_with_a_loud_word_now_and_then() -> None:
    def talk(ears: Endpointer, level: float, seconds: float) -> list[type]:
        return [type(signal) for block in tone(level, seconds) if (signal := ears.feed(block))]

    ears = Endpointer(lambda block: bool(np.abs(block).max() > 0.001), end_silence=0.6)
    talk(ears, -45, 30)
    ears.reset()
    talk(ears, -30, 1.6)
    ears.levels.single_out(1.6)
    ears.reset()
    talk(ears, -45, 2)
    assert not ears.in_speech
    assert talk(ears, -32, 0.5) == [Began]
    assert not ears.faint
    # It goes on, but is not worth listening to.
    talk(ears, -41, 3)
    assert ears.in_speech
    assert ears.faint
    ended = [signal for block in tone(-60, 1) if isinstance(signal := ears.feed(block), Ended)]
    assert [signal.faint for signal in ended] == [True]
