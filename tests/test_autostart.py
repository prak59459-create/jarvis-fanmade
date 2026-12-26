import subprocess
import sys
import time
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


def test_the_command_survives_blanks_in_the_path() -> None:
    folder = Path("C:/Users/山田 太郎/jarvis (1)")
    assert autostart.command(folder).endswith(f'cmd.exe /c ""{folder / "jarvis.bat"}" --standby"')


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a registry")
def test_start_with_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autostart, "_KEY", r"Software\JARVIS test")
    assert autostart.current() == ""
    with pytest.raises(NotPossible):
        autostart.switch_on(tmp_path)
    (tmp_path / "jarvis.bat").touch()
    autostart.switch_on(tmp_path)
    assert str(tmp_path / "jarvis.bat") in autostart.current()
    autostart.switch_off()
    autostart.switch_off()
    assert autostart.current() == ""


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has batch files")
def test_what_windows_runs(tmp_path: Path) -> None:
    folder = tmp_path / "jarvis (1)"
    folder.mkdir()
    (folder / "jarvis.bat").write_text('@echo %1> "%~dp0started.txt"\n')
    subprocess.run(autostart.command(folder), check=True)
    started = folder / "started.txt"
    ends = time.monotonic() + 20
    while time.monotonic() < ends and not (started.exists() and started.read_text()):
        time.sleep(0.1)
    assert started.read_text().strip() == "--standby"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can do it")
def test_nowhere_else(tmp_path: Path) -> None:
    assert autostart.current() == ""
    with pytest.raises(NotPossible):
        autostart.switch_on(tmp_path)
    with pytest.raises(NotPossible):
        autostart.switch_off()
