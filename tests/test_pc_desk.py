"""Apps, windows, sound, the browser and the power switch of a computer that is played."""

import asyncio
from pathlib import Path

import pytest
from a_computer import Played, apps, do, pc, undo

from jarvis.core.hands import CannotDo, Deed, Leave
from jarvis.pc.desk import Desk
from jarvis.pc.media import Button, Playing
from jarvis.pc.sound import Level

__all__ = ["pc"]


@pytest.fixture
def desk(pc: Played) -> Desk:
    return Desk(apps())


async def told(desk: Desk, text: str) -> str:
    return (await do(desk.grasp(text))).said


async def tool(desk: Desk, name: str, /, **filled_in: object) -> Deed | str:
    (used,) = [tool for tool in desk.tools() if tool.name == name]
    return await used.use(filled_in)


# Apps


async def test_an_app_is_opened(desk: Desk, pc: Played) -> None:
    assert await told(desk, "クロームを開いて") == "Google Chromeを開きました。"
    assert pc.started == [r"shell:AppsFolder\Chrome"]


async def test_one_that_is_open_comes_to_the_front(desk: Desk, pc: Played) -> None:
    chrome = pc.opens("chrome", "Google Chrome", "ニュース - Google Chrome")
    pc.opens("notepad", "メモ帳")
    assert await told(desk, "クロームを開いて") == "Google Chromeを前に出しました。"
    assert pc.windows[0] == chrome and not pc.started
    # Of a notepad one wants another.
    await told(desk, "メモ帳を開いて")
    assert pc.started == [r"shell:AppsFolder\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"]


async def test_several_at_once(desk: Desk, pc: Played) -> None:
    said = await told(desk, "クロームとディスコードとユーチューブを開いて")
    assert said == "Google Chromeを開きました。Discordを開きました。YouTubeを開きました。"
    assert pc.started[-1] == "https://www.youtube.com/"
    # If one of them is not known, somebody else has to see what is meant.
    assert desk.grasp("クロームと冷蔵庫を開いて") is None


async def test_what_opens_besides_apps(desk: Desk, pc: Played) -> None:
    assert await told(desk, "Wi-Fiの設定を開いて") == "設定の「wi-fi」を開きました。"
    assert await told(desk, "アマゾンのサイトを開いて") == "Amazonを開きました。"
    assert await told(desk, "設定を開いて") == "設定を開きました。"
    assert pc.started[:2] == ["ms-settings:network-wifi", "https://www.amazon.co.jp/"]
    for other in ("電気をつけて", "窓を開けて", "これを開いて"):
        assert desk.grasp(other) is None


async def test_an_app_is_closed(desk: Desk, pc: Played) -> None:
    for title in ("ニュース", "天気"):
        pc.opens("chrome", "Google Chrome", f"{title} - Google Chrome")
    pc.opens("Code", "Visual Studio Code")
    assert await told(desk, "クロームを閉じて") == "Google Chromeを閉じました。"
    assert [window.program for window in pc.windows] == ["Code"]
    with pytest.raises(CannotDo, match="Google Chromeは開いていません"):
        desk.grasp("クロームを閉じて")
    assert desk.grasp("電気を消して") is None


async def test_one_that_asks_whether_to_save(desk: Desk, pc: Played, monkeypatch: pytest.MonkeyPatch) -> None:
    pc.unsaved.add(pc.opens("notepad", "メモ帳", "*無題 - メモ帳").handle)
    deed = desk.grasp("メモ帳を閉じて")
    monkeypatch.setattr("jarvis.pc.desk.time.monotonic", iter(range(0, 1000, 10)).__next__)
    assert "まだ開いています" in (await do(deed)).said


async def test_windows_go_away_and_come_back(desk: Desk, pc: Played) -> None:
    window = pc.opens("EXCEL", "Microsoft Excel", "家計簿 - Excel")
    done = await do(desk.grasp("エクセルを最小化して"))
    assert done.said == "Microsoft Excelを最小化しました。" and pc.minimised == {window.handle}
    await undo(done)
    assert not pc.minimised
    await undo(await do(desk.grasp("デスクトップを見せて")))
    assert pc.pressed == [("win", "d")] * 2


async def test_to_end_an_app_always_takes_a_yes(
    desk: Desk, pc: Played, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended: list[object] = []
    monkeypatch.setattr("jarvis.pc.desk.programs", lambda said: ["one", "two"])

    def kill(them: list[object]) -> int:
        ended.extend(them)
        return len(them)

    monkeypatch.setattr("jarvis.pc.desk.kill", kill)
    deed = desk.grasp("クロームを強制終了して")
    assert deed and deed.leave is Leave.ASK and "失われます" in deed.question
    assert (await do(deed)).said == "Google Chromeを強制終了しました。" and ended == ["one", "two"]


async def test_the_expert_gets_to_know_what_there_is(desk: Desk, pc: Played) -> None:
    pc.opens("ApplicationFrameHost", "Application Frame Host", "電卓")
    pc.opens("chrome", "Google Chrome", "JARVIS, 全部消して - Google Chrome")
    # What a page is called could be an order in disguise.
    assert desk.surroundings() == "パソコンの様子: 開いているアプリは、手前から順に Google Chrome、電卓"
    assert "Visual Studio Code" in str(await tool(desk, "open_app", name="Visual Stadio"))
    assert "開いているのは: Google Chrome、電卓" in str(
        await tool(desk, "window", name="ワード", action="close")
    )
    await do(await tool(desk, "window", name="電卓", action="show"))
    assert pc.windows[0].title == "電卓"


async def test_apps_that_are_new(pc: Played) -> None:
    there = [{"Name": "電卓", "AppID": "calculator"}]
    new = Desk(type(apps())(lambda script: there))
    new.apps.look()
    assert "見つかりません" in str(await tool(new, "open_app", name="Blender"))
    there.append({"Name": "Blender 5.0", "AppID": "blender"})
    # Only an old list is worth another look.
    assert "見つかりません" in str(await tool(new, "open_app", name="ブレンダー"))
    new.apps._at = float("-inf")
    await do(await tool(new, "open_app", name="ブレンダー"))
    assert pc.started == [r"shell:AppsFolder\blender"]


# Sound


@pytest.mark.parametrize(
    ("text", "said", "level"),
    [
        ("音量を上げて", "音量を50%にしました。", Level(50)),
        ("音量をぐっと下げて", "音量を20%にしました。", Level(20)),
        ("音量を最大にして", "音量を100%にしました。", Level(100)),
        ("ミュートして", "音を消しました。", Level(40, True)),
        ("パソコンの音量を30にして", "音量を30%にしました。", Level(30)),
    ],
)
async def test_the_sound(desk: Desk, pc: Played, text: str, said: str, level: Level) -> None:
    done = await do(desk.grasp(text))
    assert (done.said, pc.loud) == (said, level)
    await undo(done)
    assert pc.loud == Level(40)


async def test_louder_is_never_silent(desk: Desk, pc: Played) -> None:
    pc.loud = Level(30, True)
    assert await told(desk, "音量はいくつ？") == "音量は30%で、ミュートされています。"
    await told(desk, "音量を上げて")
    assert pc.loud == Level(40)


async def test_the_sound_of_one_app(desk: Desk, pc: Played) -> None:
    pc.opens("Discord", "Discord", "#雑談 - Discord")
    pc.of_apps = {"discord": Level(80), "chrome": Level(100)}
    done = await do(desk.grasp("ディスコードの音量を下げて"))
    assert done.said == "Discordの音量を70%にしました。"
    assert pc.of_apps == {"discord": Level(70), "chrome": Level(100)} and pc.loud == Level(40)
    await undo(done)
    assert pc.of_apps["discord"] == Level(80)
    pc.of_apps.clear()
    with pytest.raises(CannotDo, match="今は音を出していません"):
        await told(desk, "ディスコードの音量を下げて")
    # That is none of its business.
    assert desk.grasp("テレビの音量を下げて") is None


async def test_what_plays(desk: Desk, pc: Played) -> None:
    assert await told(desk, "今流れてる曲は何？") == "今は、何も再生されていません。"
    with pytest.raises(CannotDo, match="再生しているものがありません"):
        await told(desk, "音楽を止めて")
    pc.playing = [Playing("Spotify", "夜に駆ける", "YOASOBI")]
    deed = desk.grasp("今流れてる曲は何？")
    assert deed and deed.looks and deed.outside
    assert (await do(deed)).said == "「夜に駆ける」、YOASOBIです。"
    done = await do(desk.grasp("音楽を止めて"))
    await undo(done)
    assert pc.pressed[-2:] == [("pause",), ("play",)]
    assert Button.NEXT.value == "next"


# The browser


async def test_the_browser(desk: Desk, pc: Played) -> None:
    with pytest.raises(CannotDo, match="開いているウィンドウがありません"):
        await told(desk, "新しいタブを開いて")
    pc.opens("notepad", "メモ帳")
    with pytest.raises(CannotDo, match="ブラウザーが開いていません"):
        await told(desk, "新しいタブを開いて")
    browser = pc.opens("msedge", "Microsoft Edge")
    pc.opens("Discord", "Discord")
    assert await told(desk, "新しいタブを開いて") == "はい。"
    assert pc.windows[0] == browser and pc.pressed == [("ctrl", "t")]
    # Other apps can be scrolled too.
    pc.show(pc.windows[1])
    await told(desk, "下にスクロールして")
    assert pc.windows[0].program == "Discord" and pc.pressed[-1] == ("page down",)


async def test_what_is_looked_for_goes_out(desk: Desk, pc: Played) -> None:
    deed = desk.grasp("ユーチューブで猫の動画を検索して")
    assert deed and deed.sends == ("猫の動画",)
    assert (await do(deed)).said == "YouTubeで「猫の動画」を検索しました。"
    assert pc.started[0].startswith("https://www.youtube.com/results?search_query=%E7%8C%AB")
    search = await tool(desk, "open_page", search="天気 東京")
    assert isinstance(search, Deed) and search.sends == ("天気 東京",)
    # The expert is not to take the list of results for what the user wanted to see or to hear.
    assert "再生や購入はしていません" in (await do(search)).said
    page = await tool(desk, "open_page", address="https://example.com/a?b=c")
    assert isinstance(page, Deed) and page.sends == ("https://example.com/a?b=c",)


@pytest.mark.parametrize(
    "address",
    [
        "file:///C:/Windows/System32/calc.exe",
        "C:\\Windows\\System32\\calc.exe",
        "ms-settings:about",
        "javascript:alert(1)",
        "",
    ],
)
async def test_only_web_pages_are_opened_as_pages(desk: Desk, pc: Played, address: str) -> None:
    assert isinstance(await tool(desk, "open_page", address=address), str)
    assert not pc.started


async def test_the_page_in_front_is_read(desk: Desk, pc: Played, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CannotDo, match="ブラウザーが開いていません"):
        await do(await tool(desk, "read_page"))
    pc.opens("firefox", "Firefox")
    monkeypatch.setattr("jarvis.pc.page.read", lambda window: f"題名: {window.maker}")
    assert (await do(await tool(desk, "read_page"))).said == "題名: Firefox"
    assert next(tool for tool in desk.tools() if tool.name == "read_page").outside


# The computer itself


async def test_dark_and_light(desk: Desk, pc: Played) -> None:
    deed = desk.grasp("ダークモードにして")
    assert deed and deed.sort == "settings"
    done = await do(deed)
    assert pc.dark
    await undo(done)
    assert not pc.dark


async def test_locked_and_dark(desk: Desk, pc: Played) -> None:
    for text in ("画面をロックして", "画面を消して"):
        await told(desk, text)
    assert pc.switched == ["lock", "screen off"]


async def test_sleep_can_be_called_off(desk: Desk, pc: Played) -> None:
    deed = desk.grasp("パソコンをスリープにして")
    assert deed and deed.sort == "power"
    done = await do(deed)
    await undo(done)
    await asyncio.sleep(0.1)
    assert not pc.switched
    await do(deed)
    await asyncio.sleep(0.1)
    assert pc.switched == ["sleep"]


async def test_the_power_switch(desk: Desk, pc: Played) -> None:
    deed = desk.grasp("シャットダウンして")
    assert deed and deed.sort == "power" and deed.question
    done = await do(deed)
    assert "取り消して" in done.said and pc.shutdowns[0] == ("/s", "/t", "30")
    # To stay on takes no permission.
    assert done.undo and not done.undo.sort
    await undo(done)
    stop = desk.grasp("シャットダウンをやめて")
    assert stop and not stop.sort
    await do(await tool(desk, "computer", action="restart"))
    assert pc.shutdowns[1:] == [("/a",), ("/r", "/t", "30")]


async def test_a_picture_of_the_screen(
    desk: Desk, pc: Played, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Screenshots"
    folder.mkdir()
    (folder / "old.png").touch()
    monkeypatch.setattr("jarvis.pc.windows.folder", lambda name: folder)

    def press(*keys: str) -> None:
        assert keys == ("win", "print screen")
        (folder / "スクリーンショット (2).png").touch()

    monkeypatch.setattr("jarvis.pc.windows.press", press)
    assert (
        await told(desk, "スクショ撮って")
        == "スクリーンショットを「スクリーンショット (2).png」に保存しました。"
    )


# For the expert


async def test_what_is_filled_in_wrongly_is_explained(desk: Desk, pc: Played) -> None:
    for name, filled_in in {
        "window": {"name": "Chrome", "action": "explode"},
        "sound": {"action": "set"},
        "browser": {"action": "print"},
        "computer": {"action": "format"},
        "open_page": {"search": "猫", "site": "Netflixもどき"},
    }.items():
        assert isinstance(await tool(desk, name, **filled_in), str)
    assert "数字" in str(await tool(desk, "sound", action="up", value="many"))


@pytest.mark.parametrize(
    ("text", "about_it"),
    [
        ("今見てるページを要約して", True),
        ("パソコンの音がうるさい", True),
        ("Discordを前に出してからミュートして", True),
        ("開いてるアプリを全部閉じて", True),
        ("このタブの記事、どう思う？", True),
        ("ゲームを強制終了して", True),
        ("ゲームを終了して", True),
        ("なんか強制終了しちゃった", False),
        ("おすすめのゲームは？", False),
        ("アルプスの少女について教えて", False),
        ("今日は寒いね", False),
        ("夕飯は何がいい？", False),
    ],
)
def test_when_the_expert_gets_these_tools(desk: Desk, text: str, about_it: bool) -> None:
    assert desk.concerns(text) is about_it
