# ruff: noqa: E402
"""How the type looks in different ways of drawing it. Only for a decision; goes away again."""

import os
import subprocess
import sys
from pathlib import Path

folder = Path(sys.argv[1])
if len(sys.argv) == 2:
    for scale in ("1", "1.25", "1.5", "2"):
        subprocess.run(
            [sys.executable, __file__, str(folder), scale],
            env={**os.environ, "QT_SCALE_FACTOR": scale},
            check=True,
        )
    sys.exit()

from PySide6.QtGui import QFont, QFontDatabase, QFontInfo
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QWidget

from jarvis.window import look

app = QApplication([])
look.dress(app)
page = QWidget()
grid = QGridLayout(page)
hintings = QFont.HintingPreference
row = 0
for family in (
    "Yu Gothic UI",
    "Yu Gothic UI Semibold",
    "Yu Gothic Medium",
    "BIZ UDPGothic",
    "Meiryo UI",
    "Segoe UI",
):
    for name, hinting in (
        ("usual", hintings.PreferDefaultHinting),
        ("none", hintings.PreferNoHinting),
        ("vertical", hintings.PreferVerticalHinting),
    ):
        font = QFont(family, 10)
        font.setHintingPreference(hinting)
        real = QFontInfo(font).family()
        grid.addWidget(QLabel(f"{family} / {real} / {name}"), row, 0)
        for column, size in enumerate((10, 11), 1):
            font.setPointSize(size)
            text = QLabel("富士山の高さは 3776 メートルです。静岡県と山梨県にまたがっています。")
            text.setFont(font)
            grid.addWidget(text, row, column)
        row += 1
page.adjustSize()
folder.mkdir(parents=True, exist_ok=True)
page.grab().save(str(folder / f"type-{sys.argv[2]}.png"))
print(
    [
        f
        for f in QFontDatabase.families()
        if any(k in f for k in ("Goth", "Meir", "Segoe UI", "Mincho", "Noto"))
    ]
)
