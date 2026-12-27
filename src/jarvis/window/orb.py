"""The light in the window that shows what JARVIS is doing."""

import math
from collections import deque

from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QHideEvent, QPainter, QPaintEvent, QRadialGradient, QShowEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from .look import CYAN, TEXT, paint_arc, paint_core, pen, see_through, wave

_BARS = 72
_TICKS = 60
# Pictures per second: while something moves, and while JARVIS only waits, which it may do all day.
_LIVELY, _CALM = 30, 8


class Orb(QWidget):
    """Breathes while JARVIS waits, turns while it works, and moves with the voices."""

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("JARVIS の状態")
        self._colour = self._towards = QColor(CYAN)
        self._pace = self._wanted_pace = 0.3
        self._angle = 0.0
        self._level = 0.0
        self._lively = False
        self._levels: deque[float] = deque([0.0] * (_BARS // 2), maxlen=_BARS // 2)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._go_on)

    def sizeHint(self) -> QSize:
        return QSize(264, 264)

    def become(self, colour: str, pace: float, *, lively: bool) -> None:
        """Changes to this colour. `pace` is how fast it turns; at 1 it takes about four seconds."""
        self._towards, self._wanted_pace, self._lively = QColor(colour), pace, lively
        self._tick()

    def hear(self, level: float) -> None:
        """How loud it is just now, from 0 to 1."""
        self._level = max(0.0, min(1.0, level))

    def showEvent(self, event: QShowEvent) -> None:
        self._tick()

    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        if self.isVisible():
            self._timer.start(1000 // (_LIVELY if self._lively else _CALM))

    def _go_on(self) -> None:
        if self.window().isMinimized():
            return
        passed = self._timer.interval() / 1000
        self._pace += (self._wanted_pace - self._pace) * min(1.0, 5 * passed)
        self._angle = (self._angle + 90 * self._pace * passed) % 3600
        before, share = self._levels[-1], min(1.0, 12 * passed)
        # It rises at once and falls slowly, as the needle of a meter does.
        self._levels.append(
            self._level if self._level > before else before + (self._level - before) * share / 2
        )
        self._colour = _between(self._colour, self._towards, min(1.0, 6 * passed))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = min(self.width(), self.height()) / 2 - 3
        colour, level = self._colour, self._levels[-1]
        breath = wave(self._angle * 2)

        halo = QRadialGradient(centre, radius)
        halo.setColorAt(0.0, see_through(colour, 0.16 + 0.10 * breath + 0.2 * level))
        halo.setColorAt(0.75, see_through(colour, 0.04))
        halo.setColorAt(1.0, see_through(colour, 0.0))
        painter.fillRect(self.rect(), halo)

        self._paint_ticks(painter, centre, radius, colour)
        painter.setPen(pen(see_through(colour, 0.85), 3))
        for begin in (0, 180):
            paint_arc(painter, centre, radius * 0.83, begin + self._angle, 110)
        painter.setPen(pen(see_through(colour, 0.5), 2))
        for begin in (0, 120, 240):
            paint_arc(painter, centre, radius * 0.75, begin - 1.6 * self._angle, 45)
        painter.setPen(pen(see_through(colour, 0.18), 1))
        painter.drawEllipse(centre, radius * 0.83, radius * 0.83)
        self._paint_bars(painter, centre, radius, colour)
        paint_core(painter, centre, radius * (0.44 + 0.06 * level), colour, 0.12 + 0.2 * breath + 0.6 * level)

        font = QFont(self.font())
        font.setPixelSize(round(radius * 0.115))
        font.setWeight(QFont.Weight.DemiBold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, radius * 0.035)
        painter.setFont(font)
        painter.setPen(QColor(TEXT))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "JARVIS")

    def _paint_ticks(self, painter: QPainter, centre: QPointF, radius: float, colour: QColor) -> None:
        painter.setPen(pen(see_through(colour, 0.45), 1.2))
        for number in range(_TICKS):
            inner = 0.90 if number % 5 else 0.87
            painter.drawLine(*_ray(centre, radius, 360 * number / _TICKS + 0.2 * self._angle, inner, 0.94))

    def _paint_bars(self, painter: QPainter, centre: QPointF, radius: float, colour: QColor) -> None:
        """The voices of the last second: the newest at the bottom, on both sides alike."""
        painter.setPen(pen(see_through(colour, 0.8), 2.4, Qt.PenCapStyle.RoundCap))
        half = _BARS // 2
        for number, level in enumerate(self._levels):
            away = 180 * (half - number - 0.5) / half
            for direction in (180 - away, 180 + away):
                painter.drawLine(*_ray(centre, radius, direction, 0.52, 0.535 + 0.15 * level))


def _ray(
    centre: QPointF, radius: float, direction: float, inner: float, outer: float
) -> tuple[QPointF, QPointF]:
    """A line that points away from the middle; in degrees, clockwise from the top."""
    x, y = math.sin(math.radians(direction)) * radius, -math.cos(math.radians(direction)) * radius
    return (
        QPointF(centre.x() + x * inner, centre.y() + y * inner),
        QPointF(centre.x() + x * outer, centre.y() + y * outer),
    )


def _between(colour: QColor, other: QColor, share: float) -> QColor:
    return QColor.fromRgbF(
        *(
            a + (b - a) * share
            for a, b in zip(colour.getRgbF()[:3], other.getRgbF()[:3], strict=True)  # type: ignore[index]
        )
    )
