"""What JARVIS does at home, and what it says about it: with Home Assistant played by a stand-in."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from a_home import HomeAssistant

from jarvis.core.hands import CannotDo, Deed, Done
from jarvis.home import deeds
from jarvis.home import link as line
from jarvis.home.home import NOT_THERE, REFUSED, Home
from jarvis.home.link import Link, Status


@asynccontextmanager
async def connected(ha: HomeAssistant, key: str = HomeAssistant.KEY) -> AsyncIterator[Home]:
    link = Link(ha.url, key)
    running = asyncio.create_task(link.run())
    try:
        async with asyncio.timeout(5):
            while link.status is Status.CONNECTING:
                await asyncio.sleep(0.005)
        yield Home(link, "リビング")
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


@pytest.fixture
async def ha(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[HomeAssistant]:
    monkeypatch.setattr(line, "_FIRST_WAIT", 0.02)
    monkeypatch.setattr(line, "_SETTLES", 0.02)
    monkeypatch.setattr(deeds, "_PATIENCE", 0.2)
    monkeypatch.setattr(deeds, "_LOCK_PATIENCE", 0.3)
    async with HomeAssistant().running() as ha:
        yield ha


@pytest.fixture
async def home(ha: HomeAssistant) -> AsyncIterator[Home]:
    async with connected(ha) as home:
        yield home


async def becomes(link: Link, status: Status) -> None:
    async with asyncio.timeout(2):
        while link.status is not status:
            await asyncio.sleep(0.001)


async def do(home: Home, text: str) -> Done:
    deed = home.grasp(text)
    assert deed
    return await deed.do()


@pytest.mark.parametrize(
    ("text", "said", "service", "things", "data"),
    [
        ("寝室の電気をつけて", "寝室の電気をつけました。", "light.turn_on", ("light.bed",), {}),
        (
            "電気を消して",
            "リビングの電気を消しました。",
            "light.turn_off",
            ("light.ceiling",),
            {},
        ),
        (
            "寝室のエアコンを冷房にして",
            "寝室のエアコンを冷房にしました。",
            "climate.set_hvac_mode",
            ("climate.bed",),
            {"hvac_mode": "cool"},
        ),
        (
            "寝室のエアコンをつけて",
            "寝室のエアコンを暖房でつけました。",
            "climate.set_hvac_mode",
            ("climate.bed",),
            {"hvac_mode": "heat"},
        ),
        (
            "エアコンを1度上げて",
            "リビングのエアコンを23度にしました。",
            "climate.set_temperature",
            ("climate.living",),
            {"temperature": 23.0},
        ),
        (
            "エアコンを40度にして",
            "30度までなので、リビングのエアコンを30度にしました。",
            "climate.set_temperature",
            ("climate.living",),
            {"temperature": 30.0},
        ),
        (
            "シーリングライトをもっと暗くして",
            "リビングのシーリングライトの明るさを20%にしました。",
            "light.turn_on",
            ("light.ceiling",),
            {"brightness_pct": 20.0},
        ),
        (
            "スタンドライトを赤にして",
            "リビングのスタンドライトを赤にしました。",
            "light.turn_on",
            ("light.stand",),
            {"rgb_color": [255, 0, 0]},
        ),
        (
            "シーリングライトを昼光色にして",
            "リビングのシーリングライトを昼光色にしました。",
            "light.turn_on",
            ("light.ceiling",),
            {"color_temp_kelvin": 6500},
        ),
        (
            "カーテンを閉めて",
            "リビングのカーテンを閉めます。",
            "cover.close_cover",
            ("cover.living",),
            {},
        ),
        (
            "カーテンを半分開けて",
            "リビングのカーテンの開き具合を50%にしました。",
            "cover.set_cover_position",
            ("cover.living",),
            {"position": 50},
        ),
        (
            "テレビの音を小さくして",
            "リビングのテレビの音量を10にしました。",
            "media_player.volume_set",
            ("media_player.tv",),
            {"volume_level": 0.1},
        ),
        (
            "テレビをYouTubeにして",
            "リビングのテレビの入力をYouTubeにしました。",
            "media_player.select_source",
            ("media_player.tv",),
            {"source": "YouTube"},
        ),
        (
            "サーキュレーターを強くして",
            "リビングのサーキュレーターをつけました。",
            "fan.turn_on",
            ("fan.living",),
            {},
        ),
        ("掃除して", "リビングの掃除機で掃除を始めます。", "vacuum.start", ("vacuum.cleaner",), {}),
        ("映画モードにして", "映画モードにしました。", "scene.turn_on", ("scene.movie",), {}),
        ("寝る準備をして", "「寝る準備」を実行しました。", "script.turn_on", ("script.bed_time",), {}),
        ("ブラインドを上げて", "寝室のブラインドを開けます。", "cover.open_cover", ("cover.bed",), {}),
    ],
)
async def test_what_is_wished_is_done(
    ha: HomeAssistant,
    home: Home,
    text: str,
    said: str,
    service: str,
    things: tuple[str, ...],
    data: dict[str, object],
) -> None:
    done = await do(home, text)
    assert done.said == said
    assert ha.calls == [(service, things, data)]


async def test_whatever_is_so_already_is_left_alone(ha: HomeAssistant, home: Home) -> None:
    assert (await do(home, "寝室の電気を消して")).said == "寝室の電気は、もう消えています。"
    assert (await do(home, "鍵を閉めて")).said == "玄関の鍵は、もうかかっています。"
    assert ha.calls == []
    # Nobody knows whether the remote control has reached the lamp.
    await ha.change("light.bed", "off", assumed_state=True)
    await home.link.until(lambda: bool(home.link.house.things["light.bed"].about.get("assumed_state")), 1)
    assert (await do(home, "寝室の電気を消して")).said == "寝室の電気を消しました。"
    assert ha.calls == [("light.turn_off", ("light.bed",), {})]


async def test_a_mode_and_a_temperature(ha: HomeAssistant, home: Home) -> None:
    done = await do(home, "寝室の冷房を26度でつけて")
    assert done.said == "寝室のエアコンを冷房、26度でつけました。"
    assert ha.calls == [
        ("climate.set_hvac_mode", ("climate.bed",), {"hvac_mode": "cool"}),
        ("climate.set_temperature", ("climate.bed",), {"temperature": 26.0}),
    ]


async def test_several_things_at_once(ha: HomeAssistant, home: Home) -> None:
    done = await do(home, "電気とテレビを消して寝室のエアコンをつけて")
    assert done.said == "リビングの電気とテレビを消しました。寝室のエアコンを暖房でつけました。"
    assert [call[0] for call in ha.calls] == [
        "light.turn_off",
        "media_player.turn_off",
        "climate.set_hvac_mode",
    ]


async def test_the_door_is_only_opened_after_a_yes(ha: HomeAssistant, home: Home) -> None:
    deed = home.grasp("玄関の鍵を開けて")
    assert deed and (deed.sort, deed.question) == ("locks", "玄関の鍵を開けてもよろしいですか。")
    done = await deed.do()
    assert done.said == "玄関の鍵を開けました。"
    assert done.undo and done.undo.sort == "home"
    deed = home.grasp("ガレージを開けて")
    assert deed and deed.sort == "locks"
    deed = home.grasp("玄関の鍵を閉めて")
    assert deed and deed.sort == "home"
    # To take that back is to open the door again.
    done = await deed.do()
    assert done.undo and (done.undo.sort, done.undo.question) == (
        "locks",
        "玄関のスマートロックを開けてもよろしいですか。",
    )


async def test_a_deed_is_taken_back(ha: HomeAssistant, home: Home) -> None:
    done = await do(home, "シーリングライトを10%にして")
    assert ha.states["light.ceiling"]["attributes"]["brightness"] == 26
    assert done.undo
    assert (await done.undo.do()).said == "元に戻しました。"
    assert ha.states["light.ceiling"]["attributes"]["brightness"] == 153
    done = await do(home, "映画モード")
    await home.link.until(lambda: home.link.house.things["light.ceiling"].state == "off", 1)
    assert done.undo
    await done.undo.do()
    assert ha.states["light.ceiling"]["state"] == "on"
    assert set(ha.calls[-1][2]["entities"]) == {"light.ceiling", "light.stand"}
    # Nobody knows beforehand what a script does.
    done = await do(home, "寝る準備をして")
    await home.link.until(lambda: home.link.house.things["light.kitchen"].state == "off", 1)
    assert done.undo
    await done.undo.do()
    assert set(ha.calls[-1][2]["entities"]) == {"light.kitchen"}
    done = await do(home, "掃除して")
    assert done.undo
    await done.undo.do()
    assert ha.states["vacuum.cleaner"]["state"] == "returning"


async def test_what_does_not_work_is_said(ha: HomeAssistant, home: Home) -> None:
    ha.stuck.add("light.bed")
    done = await do(home, "寝室の電気をつけて")
    assert done.said == "寝室のシーリングライトに伝えましたが、まだ変わったと確認できません。"
    ha.broken["media_player.tv"] = "The TV is not there"
    with pytest.raises(CannotDo, match=r"^リビングのテレビを操作できませんでした。$"):
        await do(home, "テレビを消して")
    await ha.change("light.kitchen", "unavailable")
    await home.link.until(lambda: not home.link.house.things["light.kitchen"].there, 1)
    with pytest.raises(CannotDo, match=r"^キッチンの照明につながりません。"):
        await do(home, "キッチンの照明を消して")


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("部屋の温度は？", "リビングの温度は21.4度です。"),
        ("寝室の温度は？", "寝室の温度は18度です。"),
        ("家の温度は？", "温度は、リビングが21.4度、寝室が18度です。"),
        ("今の消費電力は？", "家全体の消費電力は412Wです。"),
        ("リビングの湿度は何%", "リビングの湿度は38%です。"),
        (
            "玄関の状態は？",
            "玄関ドアは、閉まっています。玄関のスマートロックは、鍵がかかっています。玄関ライトは、消えています。",
        ),
        ("玄関の鍵は閉まってる？", "玄関の鍵は、鍵がかかっています。"),
        (
            "リビングの電気ついてる？",
            "リビングのシーリングライトがついています。ほかは消えています。",
        ),
        ("窓は全部閉まってる？", "寝室の窓が開いています。ほかは閉まっています。"),
        ("寝室の電気消えてる？", "寝室の電気は、消えています。"),
        (
            "リビングのエアコンの状態は？",
            "リビングのエアコンは、暖房、設定22度で動いています。室温は20.5度です。",
        ),
        ("カーテンの様子は", "リビングのカーテンは、開いています。"),
        ("掃除機はどうなってる？", "リビングのロボット掃除機は、充電台にいます。"),
        ("テレビついてる？", "リビングのテレビは、ついています。"),
    ],
)
async def test_what_it_is_like_at_home(home: Home, text: str, said: str) -> None:
    deed = home.grasp(text)
    assert deed and deed.looks
    assert (await deed.do()).said == said


async def test_the_home_changes_while_jarvis_runs(ha: HomeAssistant, home: Home) -> None:
    await ha.change("light.bed", "on", brightness=51)
    await home.link.until(lambda: home.link.house.things["light.bed"].state == "on", 1)
    deed = home.grasp("寝室の電気の状態は？")
    assert deed
    assert (await deed.do()).said == "寝室のシーリングライトは、明るさ20%でついています。"
    # A new lamp
    assert home.grasp("読書灯をつけて") is None
    ha.entities.append(
        {"entity_id": "light.reading", "area_id": "bed", "device_id": None, "aliases": ["読書灯"]}
    )
    ha.open.add("light.reading")
    await ha.change("light.reading", "off", friendly_name="Reading Light")
    await home.link.until(lambda: False, 0.1)
    async with asyncio.timeout(2):
        while "light.reading" not in home.link.house.things:
            await asyncio.sleep(0.01)
    deed = home.grasp("読書灯をつけて")
    assert deed
    assert (await deed.do()).said == "寝室のReading Lightをつけました。"


async def test_only_what_is_open_to_assistants_is_there(ha: HomeAssistant) -> None:
    ha.open -= {"lock.entrance", "climate.bed"}
    async with connected(ha) as home:
        assert "lock.entrance" not in home.link.house.things
        everything = {thing["id"]: thing for thing in await home.link.everything()}
        assert not everything["lock.entrance"]["open"] and everything["light.bed"]["open"]
        await home.link.open_up(["lock.entrance"], True)
        async with asyncio.timeout(2):
            while "lock.entrance" not in home.link.house.things:
                await asyncio.sleep(0.01)
        assert "lock.entrance" in ha.open
    # Somebody who does not look after the home may not see the list.
    ha.is_admin = False
    async with connected(ha) as home:
        assert "lock.entrance" in home.link.house.things
        assert "climate.bed" not in home.link.house.things


async def test_the_line_breaks(ha: HomeAssistant) -> None:
    async with connected(ha) as home:
        await ha.hang_up()
        await becomes(home.link, Status.UNREACHABLE)
        with pytest.raises(CannotDo, match=NOT_THERE):
            home.grasp("電気を消して")
        assert home.grasp("富士山の高さは？") is None
        await becomes(home.link, Status.ONLINE)
        assert (await do(home, "電気を消して")).said == "リビングの電気を消しました。"


async def test_a_wrong_key_is_tried_only_once(ha: HomeAssistant) -> None:
    async with connected(ha, "another") as home:
        assert home.link.status is Status.REFUSED
        with pytest.raises(CannotDo, match=REFUSED[:12]):
            home.grasp("電気を消して")
        assert home.can == () and home.cannot == ("家電の操作",)


async def test_nobody_is_there() -> None:
    link = Link("http://127.0.0.1:9", "key")
    running = asyncio.create_task(link.run())
    async with asyncio.timeout(5):
        while link.status is Status.CONNECTING:
            await asyncio.sleep(0.005)
    running.cancel()
    assert link.status is Status.UNREACHABLE
    with pytest.raises(CannotDo, match=NOT_THERE):
        Home(link).grasp("電気を消して")


async def test_the_expert_uses_the_home(ha: HomeAssistant, home: Home) -> None:
    control, state = home.tools()
    deed = await control.use({"target": "寝室の照明", "action": "on"})
    assert isinstance(deed, Deed) and deed.what == "寝室の照明をつける"
    assert (await deed.do()).said == "寝室の照明をつけました。"
    deed = await control.use({"target": "リビングのエアコン", "action": "set_temperature", "value": "24度"})
    assert isinstance(deed, Deed) and deed.what == "リビングのエアコンを24度にする"
    # That is how the list calls it that the expert has read.
    deed = await control.use({"target": "シーリングライト（照明）", "action": "off"})
    assert isinstance(deed, Deed) and deed.what == "リビングのシーリングライトを消す"
    deed = await control.use({"target": "玄関の鍵", "action": "unlock"})
    assert isinstance(deed, Deed) and deed.sort == "locks"
    assert "value に色" in str(await control.use({"target": "照明", "action": "set_color", "value": "虹"}))
    assert "という操作はありません" in str(await control.use({"target": "照明", "action": "explode"}))
    with pytest.raises(CannotDo, match="「お風呂の宇宙船」が見つかりません。家にあるのは: "):
        await control.use({"target": "お風呂の宇宙船", "action": "on"})
    assert "玄関のスマートロック: 鍵がかかっています" in str(await state.use({"target": "玄関"}))
    about = home.surroundings()
    assert "ジャービスがいる部屋: リビング" in about
    assert "\n- 寝室: " in about and "、ブラインド=閉まっています" in about
    assert "シーリングライト（照明）=明るさ60%でついています" in about
    assert "エアコン=止まっています。室温は18度です" in about
    assert "- シーン: おやすみ、映画モード、寝る準備" in about


@pytest.mark.parametrize(
    ("text", "concerned"),
    [
        ("部屋が暗いんだけど", True),
        ("ちょっと寒いな", True),
        ("まぶしい", True),
        ("映画を見るからリビングの電気をちょうどよくして、カーテンも閉めておいて", True),
        ("10分後に電気を消して", True),
        ("寝室以外の電気を全部消して", True),
        ("電気が消えてるか見てきて", True),
        ("クリスマスツリーのスイッチを入れといてよ", True),
        ("今日は寒いね", False),
        ("電気代を安くする方法を教えて", False),
        ("電気自動車と普通の車はどっちがいい？", False),
        ("銀行の窓口は何時まで開いてる？", False),
        ("テレビ番組でおすすめを教えて", False),
        ("鍵となる人物は誰", False),
        ("エアコンの仕組みを教えて", False),
        ("カーテンの選び方を教えて", False),
        ("富士山の高さは？", False),
        ("北海道の冬はどれくらい寒い？", False),
        ("ハムレットのあらすじを教えて", False),
        ("音楽の歴史について説明して", False),
        ("掃除機の選び方は？", False),
    ],
)
async def test_what_the_expert_needs_the_home_for(home: Home, text: str, concerned: bool) -> None:
    assert home.concerns(text) is concerned
