"""Opens the window, unless there is one already."""

import ctypes
import faulthandler
import hashlib
import logging
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import IO

from PySide6.QtCore import QLibraryInfo, QLocale, QObject, QTranslator, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import autostart, install
from .. import config as settings
from ..backup import copies
from ..config import Config, ConfigError
from ..guard import Guard, came_back, crash_at_once, open_log
from . import desktop, look
from .main import Window

log = logging.getLogger(__name__)

# A JARVIS that is just ending needs a moment to give everything back.
_PATIENCE = 20.0


def run(*, voice: bool, standby: bool, prepare: bool) -> int:
    """Returns when the window is closed: 0 if all went well."""
    fall = came_back()
    if sys.platform == "win32":
        # Otherwise Windows shows the icon of Python in the taskbar.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(desktop.APP_ID)
    app = QApplication(["JARVIS"])
    app.setApplicationName("JARVIS")
    # The window is hidden before everything has ended.
    app.setQuitOnLastWindowClosed(False)
    QLocale.setDefault(QLocale(QLocale.Language.Japanese))
    words = QTranslator(app)
    if words.load("qtbase_ja", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(words)
    look.dress(app)

    data = settings.home() / "data"
    try:
        place = _take_place(data, prepare)
    except autostart.AlreadyRunning:
        QMessageBox.information(None, "JARVIS", "JARVIS はもう動いています。先にそちらを終了してください。")
        return 1
    if not place:
        return 0
    traces = data / "logs" / "crash.log"
    with place, open_log(traces) as crashes:
        faulthandler.enable(crashes)
        crash_at_once()
        install.write_config()
        config = _load()
        if not config:
            return 1
        copies.keep_settings()
        # Nobody has called the one that has come back.
        window = Window(config, voice=voice, standby=standby or fall is not None)
        if fall:
            log.error("the JARVIS before this one %s", fall.why)
            window.tell_fall(fall)
        # -P: what lies in the folder that it is started from has nothing to say.
        again = [sys.executable, "-P", "-m", "jarvis", "--standby", *(() if voice else ("--text",))]
        pulse = window.feel_pulse(Guard(again, traces, fall), crashes)
        window.closing.connect(pulse.end)
        # Windows may be shutting down, too.
        app.aboutToQuit.connect(pulse.end)
        bell = Bell()
        bell.rung.connect(window.come_forward)
        window.closing.connect(bell.close)
        sys.excepthook = _tell(window)
        # Whoever starts it in a terminal may want to end it there.
        signal.signal(signal.SIGINT, lambda number, frame: window.close())
        if (not fall.open if fall else standby) and not install.missing(config):
            window.showMinimized()
        else:
            window.show()
        window.begin(prepare=prepare)
        pulse.begin()
        try:
            return app.exec()
        finally:
            pulse.over()
            sys.excepthook = sys.__excepthook__
            faulthandler.disable()


class Bell(QObject):
    """With this a second start brings the window forward that is there already."""

    # Carries what the other one was started for.
    rung = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._answer)
        QLocalServer.removeServer(_name())
        if not self._server.listen(_name()):
            log.warning("a second start will not find this window: %s", self._server.errorString())

    def close(self) -> None:
        self._server.close()

    def _answer(self) -> None:
        # It goes with the server; to delete it any earlier crashes.
        caller = self._server.nextPendingConnection()

        def heard() -> None:
            self.rung.emit(bytes(caller.readAll().data()).decode(errors="replace"))

        # Whoever has said it hangs up.
        if caller.state() == QLocalSocket.LocalSocketState.ConnectedState:
            caller.disconnected.connect(heard)
        else:
            heard()


def _ring(what: str) -> bool:
    """Whether somebody has heard it."""
    if sys.platform == "win32":
        # Only who was started by the user may let another window come to the front.
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    line = QLocalSocket()
    line.connectToServer(_name())
    if not line.waitForConnected(500):
        return False
    line.write(what.encode())
    return line.waitForBytesWritten(500)


def _name() -> str:
    """Of this JARVIS; one in another folder is another one."""
    return f"jarvis-{hashlib.sha256(str(settings.home()).lower().encode()).hexdigest()[:20]}"


def _take_place(data: Path, prepare: bool) -> IO[str] | None:
    """Makes this the only JARVIS. None if there is one: then its window has come forward."""
    ends = time.monotonic() + _PATIENCE
    while True:
        try:
            return autostart.only_one(data)
        except autostart.AlreadyRunning:
            if _ring("setup" if prepare else "show"):
                return None
            if time.monotonic() > ends:
                raise
            time.sleep(0.3)


def _load() -> Config | None:
    """The settings; None if they can't be read and the user gives up."""
    while True:
        try:
            return settings.load()
        except ConfigError as error:
            box = QMessageBox(QMessageBox.Icon.Warning, "JARVIS", f"設定に間違いがあります。\n\n{error}")
            edit = box.addButton("config.toml を開く", QMessageBox.ButtonRole.ActionRole)
            again = box.addButton("もう一度読む", QMessageBox.ButtonRole.AcceptRole)
            former = None
            if since := copies.former_settings():
                when = f"{since.month}月{since.day}日"
                former = box.addButton(f"前の設定に戻す（{when}）", QMessageBox.ButtonRole.ActionRole)
            box.addButton("終了", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(again)
            box.exec()
            if box.clickedButton() is edit:
                desktop.open_file("config.toml")
            elif former and box.clickedButton() is former:
                try:
                    copies.settings_back()
                except OSError as why:
                    QMessageBox.warning(None, "JARVIS", f"前の設定に戻せません: {why}")
            elif box.clickedButton() is not again:
                return None


def _tell(
    window: Window,
) -> Callable[[type[BaseException], BaseException, TracebackType | None], None]:
    """What happens to a mistake in this program: nobody would see it in a terminal."""

    def hook(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
        log.critical("the window failed", exc_info=(kind, error, trace))
        window.tell_failure(error)

    return hook
