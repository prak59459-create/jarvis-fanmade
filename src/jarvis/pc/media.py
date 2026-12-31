"""What plays on this computer, and the buttons for it.

Every player and every browser tells Windows what it plays, so it makes no
difference which one it is.
"""

import asyncio
import logging
import sys
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from . import windows

log = logging.getLogger(__name__)


class Button(StrEnum):
    PLAY = "play"
    PAUSE = "pause"
    NEXT = "next"
    PREVIOUS = "previous"


@dataclass(frozen=True)
class Playing:
    """Something that plays, or that would go on if somebody pressed the button."""

    # Which app it is, as Windows knows it
    app: str
    title: str
    artist: str = ""
    paused: bool = False


async def now() -> list[Playing]:
    """What plays just now comes first."""
    try:
        sessions = await _sessions()
    except _NoSessions:
        return []
    found = []
    for session in sessions:
        about = await session.try_get_media_properties_async()
        found.append(
            Playing(
                session.source_app_user_model_id,
                about.title if about else "",
                (about.artist or about.album_artist) if about else "",
                not _plays(session),
            )
        )
    return found


async def press(button: Button) -> bool:
    """Whether there was something to press it for."""
    try:
        sessions = await _sessions()
    except _NoSessions:
        # Then nobody can say what plays. There is still the key for it.
        windows.press(_KEYS[button])
        return True
    playing = [session for session in sessions if _plays(session)]
    match button:
        case Button.PAUSE:
            done = [await session.try_pause_async() for session in playing]
        case Button.PLAY:
            done = [await session.try_play_async() for session in sessions[:1] if not playing]
        case Button.NEXT:
            done = [await session.try_skip_next_async() for session in (playing or sessions)[:1]]
        case Button.PREVIOUS:
            done = [await session.try_skip_previous_async() for session in (playing or sessions)[:1]]
    return any(done)


class _NoSessions(Exception):
    """This Windows does not tell."""


_KEYS = {
    Button.PLAY: "play",
    Button.PAUSE: "play",
    Button.NEXT: "next track",
    Button.PREVIOUS: "previous track",
}
_PLAYING = 4


def _plays(session: Any) -> bool:
    return bool(session.get_playback_info().playback_status == _PLAYING)


if sys.platform == "win32":

    async def _sessions() -> list[Any]:
        """All that plays or could go on. The one that Windows thinks is meant comes before the others."""
        try:
            from winrt.windows.media import control

            async with asyncio.timeout(5):
                manager = await control.GlobalSystemMediaTransportControlsSessionManager.request_async()
        except (ImportError, OSError, TimeoutError) as error:
            log.warning("Windows does not say what plays: %s", error)
            raise _NoSessions from error
        meant = manager.get_current_session()
        first = meant.source_app_user_model_id if meant else ""
        found = list(manager.get_sessions())
        return sorted(found, key=lambda one: (not _plays(one), one.source_app_user_model_id != first))

else:

    async def _sessions() -> list[Any]:
        raise _NoSessions
