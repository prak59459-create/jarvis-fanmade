"""What rings, above everything else in the window, for as long as it does."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton

from ..core.calls import Tone
from ..core.events import Rings
from ..routines.times import length
from .parts import words


class Ringing(QFrame):
    stopped = Signal()
    # It is to ring once more after so many seconds.
    put_off = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("kind", "rings")
        self._later = 0.0
        self._text = words()
        self._stop = QPushButton()
        self._stop.setProperty("kind", "main")
        self._stop.clicked.connect(self.stopped)
        self._again = QPushButton()
        self._again.clicked.connect(lambda: self.put_off.emit(self._later))
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 12, 10)
        row.setSpacing(8)
        row.addWidget(self._text, 1)
        for button in (self._again, self._stop):
            # Whoever clicks here goes on typing where they were.
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def show_call(self, call: Rings) -> None:
        """Without a tone it has stopped."""
        self._later = call.later
        self._text.setText(call.text)
        self._stop.setText("わかった" if call.tone == Tone.NOTE else "止める")
        self._again.setText(f"あと{length(call.later)}")
        self._again.setToolTip(f"{length(call.later)}後に、もう一度鳴らします")
        self.setVisible(bool(call.tone))
