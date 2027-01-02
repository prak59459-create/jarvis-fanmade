"""The copies of what JARVIS keeps, and the way back to them."""

import asyncio
import json
import platform
import sqlite3
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from a_memory import Meant

from jarvis import autostart, config, doctor, store
from jarvis.backup import copies, daily, terminal
from jarvis.backup.copies import NoCopy
from jarvis.backup.daily import Daily
from jarvis.config import BackupConfig
from jarvis.memory.library import Library, Sort
from jarvis.memory.notes import Kind, Notes, Source
from jarvis.routines.rules import Kind as What
from jarvis.routines.rules import Rule, Rules
from jarvis.routines.times import Once
from jarvis.store import open_store


@pytest.fixture
def file(home: Path) -> Path:
    return home / "data" / "jarvis.db"


@pytest.fixture
def elsewhere(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Another drive."""
    return tmp_path_factory.mktemp("elsewhere")


def learn(file: Path, *notes: str) -> None:
    there = open_store(file)
    for text in notes:
        Notes(there).add(text, Kind.FACT, Source.SAID)
    there.close()


def known(file: Path) -> list[str]:
    there = open_store(file)
    try:
        return [note.text for note in Notes(there).all]
    finally:
        there.close()


def spoil(file: Path) -> None:
    file.write_bytes(b"this is no database" * 100)


def date(file: Path, at: datetime) -> Path:
    """Makes a copy as old as that."""
    with zipfile.ZipFile(file) as old:
        about = json.loads(old.read("about.json")) | {"made": at.isoformat(timespec="seconds")}
        content = {name: old.read(name) for name in old.namelist()} | {"about.json": json.dumps(about)}
    file.unlink()
    target = file.with_name(f"jarvis-{at:%Y-%m-%d-%H%M%S}.zip")
    with zipfile.ZipFile(target, "w") as new:
        for name, what in content.items():
            new.writestr(name, what)
    return target


def dates() -> list[str]:
    return [f"{copy.made:%m-%d %H:%M}" for copy in copies.there_are()]


AN_HOUR_AGO = datetime.now().replace(microsecond=0) - timedelta(hours=1)


# What is in them


async def test_what_nobody_could_bring_back_is_in_a_copy(home: Path, file: Path) -> None:
    there = open_store(file)
    library = Library(there, Meant())
    Notes(there).add("誕生日は5月3日", Kind.FACT, Source.SAID)
    Rules(there).add(Rule(What.TIMER, Once(datetime.now() + timedelta(hours=1), 3600)))
    library.put(Sort.TALK, "1", "京都の旅行の話", ["京都の宿は駅の近くにする。"], stamp="", at=1.0)
    library.put(Sort.FILE, "C:/a.txt", "a.txt", ["会議の議事録。"], stamp="1", at=1.0)
    there.execute("UPDATE passages SET vector = ?", (b"1234",))
    there.commit()
    (home / "config.toml").write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    (home / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")

    # JARVIS goes on meanwhile.
    made = copies.make()
    assert (made.notes, made.rules, made.is_from_here) == (1, 1, True) and made.has_memory and made.has_setup
    assert made.holds == {"about.json", "config.toml", "jarvis.db", "mcp.json"}
    assert copies.there_are() == [made]
    assert [one.name for one in (home / "data" / "backup").iterdir()] == [made.file.name]
    there.close()

    Notes(there := open_store(file)).add("あとで覚えたこと", Kind.FACT, Source.SAID)
    there.close()
    copies.take_back(made, memory=True, setup=False)
    assert known(file) == ["誕生日は5月3日"]
    there = open_store(file)
    library = Library(there, Meant())
    # The user's own papers are read again; the talks are not there any more, except here.
    assert library.count(Sort.FILE) == 0
    assert [passage.text for passage in await library.find("京都の宿", (Sort.TALK, Sort.FILE), 3)] == [
        "京都の宿は駅の近くにする。"
    ]
    assert library.waiting == 1
    there.close()


def test_a_copy_of_nothing_much(home: Path) -> None:
    made = copies.make()
    assert (made.notes, made.has_memory, made.has_setup) == (0, False, False)
    with pytest.raises(NoCopy, match="記憶が入っていません"):
        copies.take_back(made, memory=True, setup=False)


def test_a_damaged_file_does_not_push_out_the_good_copies(file: Path) -> None:
    learn(file, "大事なこと")
    made = copies.make()
    spoil(file)
    with pytest.raises(NoCopy, match="傷んでいます"):
        copies.make()
    assert copies.there_are() == [made]


def test_what_stays(file: Path) -> None:
    learn(file, "大事なこと")
    now = datetime.now()
    for days in range(1, 60):
        for hour in (9, 21):
            date(copies.make().file, (now - timedelta(days=days)).replace(hour=hour))
    made = copies.make()
    there = [copy.made for copy in copies.there_are()]
    assert there[0] == made.made and len(there) <= 3 + 7 + 4
    those_days = {at.date() for at in there}
    assert {(now - timedelta(days=back)).date() for back in range(7)} <= those_days
    weeks = {at.isocalendar()[:2] for at in there}
    assert len(weeks) == 4 and min(there) >= now - timedelta(days=35)
    # Of a day that is over, the last one is enough.
    assert all(at.hour == 21 for at in there[3:])


def test_two_at_once_are_two(file: Path) -> None:
    learn(file, "大事なこと")
    first = copies.make()
    learn(file, "次のこと")
    second = copies.make()
    assert [copy.notes for copy in copies.there_are()] == [2, 1] and second.made > first.made


def test_the_last_ones_stay_however_old_they_are(file: Path) -> None:
    learn(file, "大事なこと")
    for days in (300, 200, 100):
        date(copies.make().file, datetime.now() - timedelta(days=days))
    copies.make()
    assert len(copies.there_are()) == 3


# The way back


def test_even_the_way_back_can_be_taken_back(home: Path, file: Path) -> None:
    learn(file, "前から知っていること")
    (home / "config.toml").write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    first = copies.look_into(date(copies.make().file, AN_HOUR_AGO))
    learn(file, "そのあとのこと")
    (home / "config.toml").write_text("[quick]\nthreads = 1\n", encoding="utf-8")
    (home / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")

    copies.take_back(first, memory=True, setup=True)
    assert known(file) == ["前から知っていること"] and config.load().quick.threads == 3
    # There were no tools then.
    assert not (home / "mcp.json").exists()

    newest, _ = copies.there_are()
    copies.take_back(newest, memory=True, setup=False)
    assert known(file) == ["前から知っていること", "そのあとのこと"] and config.load().quick.threads == 3
    copies.take_back(newest, memory=False, setup=True)
    assert config.load().quick.threads == 1 and (home / "mcp.json").exists()


def test_what_can_not_be_copied_is_put_aside(home: Path, file: Path) -> None:
    learn(file, "大事なこと")
    made = copies.make()
    spoil(file)
    copies.take_back(made, memory=True, setup=False)
    assert known(file) == ["大事なこと"]
    (aside,) = file.parent.glob("jarvis.db.broken-*")
    assert aside.read_bytes().startswith(b"this is no database")


@pytest.mark.parametrize(
    ("name", "content", "says"),
    [
        ("jarvis.db", b"this is no database" * 100, "この控えは壊れています"),
        ("config.toml", b"[quick]\nthreads = 999\n", "この控えの設定は使えません"),
        ("mcp.json", b"[]", "mcp.json は使えません"),
    ],
)
def test_what_can_not_be_used_changes_nothing(
    home: Path, file: Path, elsewhere: Path, name: str, content: bytes, says: str
) -> None:
    learn(file, "大事なこと")
    (home / "config.toml").write_text("[quick]\nthreads = 1\n", encoding="utf-8")
    (home / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    out = copies.write_out(elsewhere / "mine")
    with zipfile.ZipFile(out) as old:
        rest = {there: old.read(there) for there in old.namelist() if there != name}
    with zipfile.ZipFile(out, "w") as new:
        for there, what in {**rest, name: content}.items():
            new.writestr(there, what)
    learn(file, "そのあとのこと")
    with pytest.raises(NoCopy, match=says):
        copies.take_back(copies.look_into(out), memory=True, setup=True)
    assert known(file) == ["大事なこと", "そのあとのこと"] and config.load().quick.threads == 1


def test_a_copy_of_a_newer_jarvis(file: Path) -> None:
    learn(file, "大事なこと")
    with sqlite3.connect(file) as there:
        there.execute("PRAGMA user_version = 99")
    made = copies.make()
    with pytest.raises(NoCopy, match="先に JARVIS を更新"):
        copies.take_back(made, memory=True, setup=False)


@pytest.mark.parametrize("content", [b"", b"no zip", None])
def test_what_is_no_copy(elsewhere: Path, content: bytes | None) -> None:
    file = elsewhere / "photos.zip"
    if content is None:
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("photo.jpg", b"...")
    else:
        file.write_bytes(content)
    with pytest.raises(NoCopy, match=r"photos\.zip は JARVIS の控えではない"):
        copies.look_into(file)


def test_to_another_computer(
    home: Path, file: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    learn(file, "大事なこと")
    (models := elsewhere / "models").mkdir()
    there, gone = json.dumps(str(models)), json.dumps(str(elsewhere / "gone"))
    (home / "config.toml").write_text(
        f'# よく使う\nmodels_path = {there}\n[quick]\nthreads = 3\n[mic]\ndevice = "USB マイク"\n'
        f'[voice]\nengine_path = {gone}\ndevice = "ヘッドホン"\n[home]\nmachine = true\n'
        f"[backup]\nalso = {gone}\n",
        encoding="utf-8",
    )
    tools = {
        "files": {
            "command": "npx",
            "args": ["-y", "files"],
            "allow": {"read": "auto"},
            "known": {"read": "x"},
        },
        "web": {"url": "https://example.com/mcp", "disabled": True},
    }
    (home / "mcp.json").write_text(json.dumps({"mcpServers": tools}), encoding="utf-8")
    out = copies.write_out(elsewhere)
    assert out.name == f"JARVIS {datetime.now():%Y-%m-%d}.zip"

    monkeypatch.setattr(platform, "node", lambda: "NEW-PC")
    for name in ("config.toml", "mcp.json", "data/jarvis.db"):
        (home / name).unlink()
    copy = copies.look_into(out)
    assert not copy.is_from_here
    copies.take_back(copy, memory=True, setup=True)
    assert known(file) == ["大事なこと"]
    now = config.load()
    assert (now.models_path, now.voice.engine_path, now.backup.also) == (str(models), "", "")
    assert (now.quick.threads, now.mic.device, now.voice.device, now.home.machine) == (3, "", "", False)
    assert "# よく使う" in (home / "config.toml").read_text(encoding="utf-8")
    # A program from a file is not started before the user has looked at it here.
    assert json.loads((home / "mcp.json").read_text(encoding="utf-8"))["mcpServers"] == {
        "files": {"command": "npx", "args": ["-y", "files"], "disabled": True},
        "web": {"url": "https://example.com/mcp", "disabled": True},
    }


# When JARVIS starts


def test_a_damaged_memory_comes_back(file: Path) -> None:
    learn(file, "大事なこと")
    date(copies.make().file, AN_HOUR_AGO - timedelta(hours=1))
    learn(file, "次のこと")
    good = date(copies.make().file, AN_HOUR_AGO)
    bad = copies.make().file
    bad.write_bytes(bad.read_bytes()[:-400])
    learn(file, "最後のこと")
    spoil(file)

    there, told = copies.open_memory()
    assert [note.text for note in Notes(there).all] == ["大事なこと", "次のこと"]
    assert copies.look_into(good).called in told and "控えに戻しました" in told
    there.close()
    assert len(list(file.parent.glob("jarvis.db.broken-*"))) == 1
    there, told = copies.open_memory()
    assert told == ""
    there.close()


def test_a_damaged_memory_without_any_copy(file: Path) -> None:
    file.parent.mkdir()
    spoil(file)
    there, told = copies.open_memory()
    assert not Notes(there).all and "空から始めます" in told and "jarvis.db.broken-" in told
    there.close()


def test_a_memory_that_is_gone(file: Path) -> None:
    there, told = copies.open_memory()
    # So it is the first time.
    assert told == ""
    there.close()
    learn(file, "大事なこと")
    copies.make()
    file.unlink()
    there, told = copies.open_memory()
    # The user may have wanted it so.
    assert not Notes(there).all and "「控えと引っ越し」" in told
    there.close()


def test_without_a_memory_rather_than_not_at_all(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    learn(file, "大事なこと")

    def refuse(where: Path | None) -> store.Store:
        if where:
            raise sqlite3.OperationalError("unable to open database file")
        return open_store(None)

    monkeypatch.setattr(copies, "open_store", refuse)
    monkeypatch.setattr(copies, "_PAUSE", 0.0)
    there, told = copies.open_memory()
    assert "今回は、何も覚えておけません" in told and "unable to open" in told
    Notes(there).add("すぐ忘れること", Kind.FACT, Source.SAID)
    there.close()
    assert known(file) == ["大事なこと"]


def test_there_is_a_copy_from_before_an_update(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    learn(file, "大事なこと")
    copies.open_memory()[0].close()
    assert copies.there_are() == []
    monkeypatch.setattr(store, "_STEPS", (*store._STEPS, "CREATE TABLE more (id INTEGER PRIMARY KEY);"))
    monkeypatch.setattr(store, "VERSION", store.VERSION + 1)
    there, _ = copies.open_memory()
    assert there.execute("SELECT count(*) FROM more").fetchone()[0] == 0
    there.close()
    (made,) = copies.there_are()
    with zipfile.ZipFile(made.file) as archive:
        archive.extract("jarvis.db", file.parent / "old")
    with sqlite3.connect(file.parent / "old" / "jarvis.db") as old:
        assert old.execute("PRAGMA user_version").fetchone()[0] == store.VERSION - 1


# What was forgotten


def test_what_was_forgotten_is_in_no_copy(file: Path, elsewhere: Path, tmp_path: Path) -> None:
    learn(file, "秘密のこと")
    date(copies.make().file, AN_HOUR_AGO)
    also = elsewhere / "JARVIS"
    copies.begin_also(also)
    assert len(list(also.iterdir())) == 1
    away = also.rename(elsewhere / "away")

    # The other drive is not there just now.
    file.unlink()
    learn(file, "新しいこと")
    with pytest.raises(NoCopy):
        copies.start_over(elsewhere / "nowhere" / "JARVIS")
    (made,) = copies.there_are()
    assert made.notes == 1 and made.made > AN_HOUR_AGO
    away.rename(also)
    copies.put_also(also)
    assert [one.name for one in also.iterdir()] == [made.file.name]


# The other place


def test_another_computer_may_put_its_own_there(
    file: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    learn(file, "大事なこと")
    with monkeypatch.context() as there:
        there.setattr(platform, "node", lambda: "OTHER-PC")
        for hours in range(6):
            made = date(copies.make().file, AN_HOUR_AGO - timedelta(hours=hours))
            made.rename(elsewhere / made.name)
    (elsewhere / "notes.txt").write_text("…")
    for minutes in reversed(range(6)):
        date(copies.make().file, datetime.now() - timedelta(minutes=minutes))
        copies.put_also(elsewhere)
    mine = [copy for copy in copies.there_are(elsewhere) if copy.is_from_here]
    assert len(copies.there_are(elsewhere)) - len(mine) == 6 and 3 <= len(mine) < 6
    assert (elsewhere / "notes.txt").exists()


def test_the_usual_place_is_no_other_place(home: Path) -> None:
    with pytest.raises(NoCopy, match="いつもの置き場所"):
        copies.begin_also(home / "data" / "backup" / "more")


# The settings alone


def test_the_former_settings(home: Path) -> None:
    file = home / "config.toml"
    assert copies.former_settings() is None
    # There are none, and that is fine.
    copies.keep_settings()
    assert copies.former_settings() is None
    file.write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    copies.keep_settings()
    file.write_text("[quick]\nthreads = いっぱい\n", encoding="utf-8")
    assert copies.former_settings()
    copies.settings_back()
    assert config.load().quick.threads == 3
    (aside,) = home.glob("config.toml.broken-*")
    assert "いっぱい" in aside.read_text(encoding="utf-8")


# Every day


class Days:
    """A Daily that looks as often as it can."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **settings: object) -> None:
        self.told: list[str] = []
        self.daily = Daily(BackupConfig(**settings), self.told.append)  # type: ignore[arg-type]
        monkeypatch.setattr(daily, "_FIRST_LOOK", 0.0)
        monkeypatch.setattr(daily, "_LOOK_AGAIN", 0.01)

    async def go_by(self, until: Callable[[], object] = lambda: True) -> None:
        """Until it is so, and a little longer, for there may come more than there should."""
        looking = asyncio.create_task(self.daily.run())
        async with asyncio.timeout(20):
            while not await asyncio.to_thread(until):
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        async with self.daily._one_at_a_time:
            looking.cancel()


async def test_there_is_one_of_each_day(file: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    learn(file, "大事なこと")
    days = Days(monkeypatch, also=str(elsewhere))
    await days.go_by(lambda: copies.there_are(elsewhere))
    (made,) = copies.there_are()
    assert [copy.file.name for copy in copies.there_are(elsewhere)] == [made.file.name]
    for one in (made.file, elsewhere / made.file.name):
        date(one, datetime.now() - timedelta(days=1))
    await days.go_by(lambda: len(copies.there_are(elsewhere)) == 2)
    assert len(copies.there_are()) == 2 and len(copies.there_are(elsewhere)) == 2
    assert days.told == []


async def test_a_day_without_a_copy(file: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    learn(file, "大事なこと")
    days = Days(monkeypatch, daily=False, also=str(elsewhere / "nowhere" / "JARVIS"))
    await days.go_by()
    assert copies.there_are() == [] and days.told == []
    spoil(file)
    days.daily.config = BackupConfig(also=str(elsewhere / "nowhere" / "JARVIS"))
    await days.go_by(lambda: days.told)
    # Once is enough, and a drive that is not there is nothing to speak of.
    assert len(days.told) == 1 and "今日の控えを作れません" in days.told[0]


async def test_if_it_can_not_start_over(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    learn(file, "秘密のこと")
    copies.make()
    days = Days(monkeypatch)
    spoil(file)
    await days.daily.start_over()
    assert copies.there_are() == [] and "控えを作り直せません" in days.told[0]


def test_the_check_tells_how_it_is(file: Path, elsewhere: Path) -> None:
    def found() -> list[tuple[str, bool]]:
        return [(one.what, one.ok) for one in doctor.memory(config.load())]

    # Before the first start there is nothing to be seen.
    assert found() == []
    learn(file, "大事なこと")
    assert found() == [("記憶のファイル", True), ("控え", False)]
    copies.make()
    config.change({"backup.also": str(elsewhere / "gone")})
    assert found() == [("記憶のファイル", True), ("控え", True), ("控えのほかの場所", False)]
    spoil(file)
    (damaged, *_) = doctor.memory(config.load())
    assert not damaged.ok and damaged.needed and damaged.detail == "傷んでいます"


# In the terminal


def say(capsys: pytest.CaptureFixture[str], wish: str | None, *what: str, setup: bool = False) -> str:
    done = terminal.choose(wish, what, setup=setup)
    out = capsys.readouterr().out
    return out if done else f"NO {out}"


def test_with_commands(home: Path, file: Path, elsewhere: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert "控えはまだありません" in say(capsys, None)
    learn(file, "大事なこと")
    (home / "config.toml").write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    assert "作りました" in say(capsys, "now")
    (made,) = copies.there_are()
    date(made.file, AN_HOUR_AGO)
    learn(file, "次のこと")
    (home / "config.toml").write_text("[quick]\nthreads = 1\n", encoding="utf-8")
    say(capsys, "now")
    shown = say(capsys, None)
    assert "毎日の控え: オン" in shown and "覚えていること 2 件" in shown
    assert f"2  {AN_HOUR_AGO:%Y-%m-%d %H:%M}  覚えていること 1 件" in shown

    assert "控えに戻しました" in say(capsys, "restore", "2")
    assert known(file) == ["大事なこと"] and config.load().quick.threads == 1
    there = next(str(number) for number, copy in enumerate(copies.there_are(), 1) if copy.made == AN_HOUR_AGO)
    assert "控えに戻しました" in say(capsys, "restore", there, setup=True)
    assert config.load().quick.threads == 3

    assert "NO" in say(capsys, "restore") and "NO" in say(capsys, "drop", "99")
    before = len(copies.there_are())
    assert "消しました" in say(capsys, "drop", "1") and len(copies.there_are()) == before - 1

    out = elsewhere / "my own.zip"
    assert str(out) in say(capsys, "save", *str(out).split())
    file.unlink()
    assert "控えに戻しました" in say(capsys, "load", str(out)) and known(file) == ["大事なこと"]
    assert "NO" in say(capsys, "load", str(elsewhere / "nothing.zip"))

    assert "にも置きます" in say(capsys, "also", str(elsewhere))
    assert config.load().backup.also == str(elsewhere) and copies.there_are(elsewhere)
    assert "置きません" in say(capsys, "also", "off") and not config.load().backup.also
    assert "作りません" in say(capsys, "off") and not config.load().backup.daily
    assert "毎日作ります" in say(capsys, "on") and config.load().backup.daily


def test_with_commands_while_the_settings_are_broken(
    home: Path, file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert "NO 前の設定は残っていません" in say(capsys, "settings")
    (home / "config.toml").write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    copies.keep_settings()
    copies.make()
    (home / "config.toml").write_text("[quick]\nthreads = 100\n", encoding="utf-8")
    shown = say(capsys, None)
    assert "quick.threads" in shown and "jarvis.bat backup settings" in shown and "  1  " in shown
    with autostart.only_one(home / "data"), pytest.raises(autostart.AlreadyRunning):
        say(capsys, "settings")
    assert "の設定に戻しました" in say(capsys, "settings") and config.load().quick.threads == 3
