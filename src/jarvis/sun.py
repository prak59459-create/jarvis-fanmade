"""When the sun rises and sets, worked out from where one is. It is right to a minute or two."""

import math
from datetime import UTC, date, datetime, timedelta

# The sun counts as down when its upper edge is, and the air lifts it a little.
_EDGE = -0.833


def rises(day: date, latitude: float, longitude: float) -> datetime | None:
    """In the time of this computer. None if it does not rise on that day, or does not set."""
    return _passes(day, latitude, longitude, -1)


def sets(day: date, latitude: float, longitude: float) -> datetime | None:
    return _passes(day, latitude, longitude, 1)


def _passes(day: date, latitude: float, longitude: float, side: int) -> datetime | None:
    # Days since noon of the first of January 2000, at which the sun is highest here
    noon = (day - date(2000, 1, 1)).days - longitude / 360
    anomaly = math.radians((357.5291 + 0.98560028 * noon) % 360)
    centre = 1.9148 * math.sin(anomaly) + 0.02 * math.sin(2 * anomaly) + 0.0003 * math.sin(3 * anomaly)
    along = math.radians((math.degrees(anomaly) + centre + 180 + 102.9372) % 360)
    highest = noon + 0.0053 * math.sin(anomaly) - 0.0069 * math.sin(2 * along)
    tilt = math.asin(math.sin(along) * math.sin(math.radians(23.44)))
    here = math.radians(latitude)
    part = (math.sin(math.radians(_EDGE)) - math.sin(here) * math.sin(tilt)) / (
        math.cos(here) * math.cos(tilt)
    )
    if abs(part) > 1:
        return None
    turned = highest + side * math.degrees(math.acos(part)) / 360
    at = datetime(2000, 1, 1, 12, tzinfo=UTC) + timedelta(days=turned)
    return at.astimezone().replace(tzinfo=None)
