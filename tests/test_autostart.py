import sys
from pathlib import Path

import pytest

from jarvis import autostart
from jarvis.autostart import AlreadyRunning, NotPossible, only_one


def test_only_one_jarvis(tmp_path: Path) -> None:
    first = only_one(tmp_path / "data")
    with pytest.raises(AlreadyRunning):
        only_one(tmp_path / "data")
    first.close()
    only_one(tmp_path / "data").close()


def test_whose_command_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    folder = Path("C:/Users/山田 太郎/jarvis")
    # What earlier versions have put there still works, and is just as good.
    batch = f'cmd.exe /c start "JARVIS" /min cmd.exe /c ""{folder / "jarvis.bat"}" --standby"'
    for command, ours in (
        (autostart.command(folder), True),
        (batch, True),
        (autostart.command(folder.with_name("jarvis 2")), False),
        ("", False),
    ):
        monkeypatch.setattr(autostart, "current", lambda command=command: command)
        assert autostart.is_on(folder) is ours


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a registry")
def test_start_with_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autostart, "_KEY", r"Software\JARVIS test")
    assert autostart.current() == ""
    with pytest.raises(NotPossible):
        autostart.switch_on(tmp_path)
    program = autostart.program(tmp_path)
    program.parent.mkdir(parents=True)
    program.touch()
    autostart.switch_on(tmp_path)
    assert autostart.current() == f'"{program}" --standby'
    autostart.switch_off()
    autostart.switch_off()
    assert autostart.current() == ""


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can do it")
def test_nowhere_else(tmp_path: Path) -> None:
    assert autostart.current() == ""
    with pytest.raises(NotPossible):
        autostart.switch_on(tmp_path)
    with pytest.raises(NotPossible):
        autostart.switch_off()
