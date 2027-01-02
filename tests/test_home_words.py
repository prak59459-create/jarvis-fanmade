"""What JARVIS makes of what is said about the home."""

import contextlib

import pytest
from a_home import AREAS, home

from jarvis.home.things import Measure, build
from jarvis.home.words import Act, NotThere, Of, Reader, Setting, Unclear

LIVING = ("light.ceiling", "light.stand")
BRIGHT = Of.BRIGHTNESS
WARM = Of.TEMPERATURE


def read(
    text: str, room: str = "リビング", **states: str
) -> list[tuple[Act, tuple[str, ...], tuple[Setting, ...]]]:
    house = home(**states)
    return [
        (w.act, tuple(t.id for t in w.things), w.settings) for w in Reader(lambda: house, room).read(text)
    ]


@pytest.mark.parametrize(
    ("text", "act", "things"),
    [
        ("電気をつけて", Act.ON, LIVING),
        ("電気つけて", Act.ON, LIVING),
        ("部屋の電気をつけてください", Act.ON, LIVING),
        ("リビングの電気を消して", Act.OFF, LIVING),
        ("リビングの照明、消してくれる？", Act.OFF, LIVING),
        ("居間の明かりを消してもらえますか", Act.OFF, LIVING),
        ("寝室のライトを点けて", Act.ON, ("light.bed",)),
        ("寝室消して", Act.OFF, ("light.bed",)),
        ("玄関の電気をオンにして", Act.ON, ("light.entrance",)),
        ("玄関の電気オン", Act.ON, ("light.entrance",)),
        ("スタンドライトをつけて", Act.ON, ("light.stand",)),
        ("リビングのスタンドライトをつけて", Act.ON, ("light.stand",)),
        ("シーリングライトを消して", Act.OFF, ("light.ceiling",)),
        ("寝室のシーリングライトをつけて", Act.ON, ("light.bed",)),
        ("リビングと寝室の電気を消して", Act.OFF, (*LIVING, "light.bed")),
        (
            "家中の電気を全部消して",
            Act.OFF,
            ("light.bed", "light.ceiling", "light.entrance", "light.kitchen", "light.stand"),
        ),
        (
            "電気全部消して",
            Act.OFF,
            ("light.bed", "light.ceiling", "light.entrance", "light.kitchen", "light.stand"),
        ),
        ("書斎の電気を消して", None, ()),
        ("エアコンをつけて", Act.ON, ("climate.living",)),
        ("クーラー消して", Act.OFF, ("climate.living",)),
        ("寝室のエアコンを切って", Act.OFF, ("climate.bed",)),
        ("テレビを消して", Act.OFF, ("media_player.tv",)),
        ("換気扇を回して", None, ()),
        ("換気扇をつけて", Act.ON, ("switch.vent",)),
        ("換気扇止めて", Act.STOP, ("switch.vent",)),
        ("加湿器をつけておいて", Act.ON, ("switch.humidifier",)),
        ("電気ケトルをつけて", Act.ON, ("switch.kettle",)),
        ("クリスマスツリーをつけて", Act.ON, ("switch.tree",)),
        ("カーテンを開けて", Act.OPEN, ("cover.living",)),
        ("カーテンを閉めて", Act.CLOSE, ("cover.living",)),
        ("寝室のカーテンを開けて", Act.OPEN, ("cover.bed",)),
        ("ブラインドを下ろして", Act.CLOSE, ("cover.bed",)),
        ("ブラインドを上げて", Act.OPEN, ("cover.bed",)),
        ("ガレージを開けて", Act.OPEN, ("cover.garage",)),
        ("玄関を閉めて", Act.LOCK, ("lock.entrance",)),
        ("鍵を閉めて", Act.LOCK, ("lock.entrance",)),
        ("鍵をかけて", Act.LOCK, ("lock.entrance",)),
        ("玄関の鍵を閉めて", Act.LOCK, ("lock.entrance",)),
        ("玄関の鍵を開けて", Act.UNLOCK, ("lock.entrance",)),
        ("鍵開けて", Act.UNLOCK, ("lock.entrance",)),
        ("解錠して", Act.UNLOCK, ("lock.entrance",)),
        ("スマートロックを解除して", None, ()),
        ("映画モードにして", Act.RUN, ("scene.movie",)),
        ("映画モード", Act.RUN, ("scene.movie",)),
        ("映画モードをつけて", Act.RUN, ("scene.movie",)),
        ("寝る準備をして", Act.RUN, ("script.bed_time",)),
        ("寝る準備", Act.RUN, ("script.bed_time",)),
        ("おやすみ", Act.RUN, ("scene.good_night",)),
        ("掃除機をかけて", Act.CLEAN, ("vacuum.cleaner",)),
        ("掃除して", Act.CLEAN, ("vacuum.cleaner",)),
        ("ロボット掃除機を止めて", Act.STOP, ("vacuum.cleaner",)),
        ("掃除機を充電に戻して", Act.RETURN, ("vacuum.cleaner",)),
        ("テレビをミュートにして", Act.MUTE, ("media_player.tv",)),
        ("寝室の音楽を止めて", Act.STOP, ("media_player.speaker",)),
        ("スピーカーで次の曲をかけて", Act.NEXT, ("media_player.speaker",)),
        ("消して、リビングの電気", Act.OFF, LIVING),
    ],
)
def test_things_are_switched(text: str, act: Act | None, things: tuple[str, ...]) -> None:
    if act is None:
        with contextlib.suppress(NotThere):
            assert read(text) == []
        return
    ((done, what, settings),) = read(text)
    assert (done, set(what), settings) == (act, set(things), ())


@pytest.mark.parametrize(
    ("text", "things", "settings"),
    [
        ("電気をもっと明るくして", ("light.ceiling", "light.stand"), [Setting(BRIGHT, by=40)]),
        ("電気をちょっと暗くして", ("light.ceiling", "light.stand"), [Setting(BRIGHT, by=-10)]),
        ("寝室を明るくして", ("light.bed",), [Setting(BRIGHT, by=25)]),
        ("リビングの電気を50%にして", LIVING, [Setting(BRIGHT, 50)]),
        ("明るさを三十パーセントに", LIVING, [Setting(BRIGHT, 30)]),
        ("電気を半分の明るさにして", LIVING, [Setting(BRIGHT, 50)]),
        ("電気を一番明るくして", LIVING, [Setting(BRIGHT, float("inf"))]),
        ("スタンドライトを赤にして", ("light.stand",), [Setting(Of.COLOUR, "赤")]),
        ("リビングの電気を電球色にして", LIVING, [Setting(Of.COLOUR, "電球色")]),
        ("エアコンを26度にして", ("climate.living",), [Setting(WARM, 26)]),
        ("エアコン二十六度半にして", ("climate.living",), [Setting(WARM, 26.5)]),
        ("エアコンの温度を2度上げて", ("climate.living",), [Setting(WARM, by=2)]),
        ("エアコンを1度下げて", ("climate.living",), [Setting(WARM, by=-1)]),
        ("設定温度を24度に下げて", ("climate.living",), [Setting(WARM, 24)]),
        ("26度にして", ("climate.living",), [Setting(WARM, 26)]),
        ("寝室のエアコンを冷房にして", ("climate.bed",), [Setting(Of.MODE, "冷房")]),
        ("部屋を涼しくして", ("climate.living",), [Setting(WARM, by=-1)]),
        ("テレビの音量を15にして", ("media_player.tv",), [Setting(Of.VOLUME, 15)]),
        ("テレビの音を小さくして", ("media_player.tv",), [Setting(Of.VOLUME, by=-10)]),
        ("音量を下げて", ("media_player.tv",), [Setting(Of.VOLUME, by=-10)]),
        ("テレビをYouTubeにして", ("media_player.tv",), [Setting(Of.SOURCE, "YouTube")]),
        ("カーテンを半分開けて", ("cover.living",), [Setting(Of.POSITION, 50)]),
        ("カーテンを30%閉めて", ("cover.living",), [Setting(Of.POSITION, 70)]),
        ("サーキュレーターを強くして", ("fan.living",), [Setting(Of.SPEED, by=25)]),
        ("サーキュレーターの風量を30%にして", ("fan.living",), [Setting(Of.SPEED, 30)]),
    ],
)
def test_things_are_set(text: str, things: tuple[str, ...], settings: list[Setting]) -> None:
    assert read(text) == [(Act.SET, things, tuple(settings))]


def test_a_mode_and_a_temperature_together() -> None:
    cool = (Setting(Of.MODE, "冷房"), Setting(WARM, 26))
    assert read("冷房を26度でつけて") == [(Act.ON, ("climate.living",), cool)]
    assert read("寝室の暖房をつけて") == [(Act.ON, ("climate.bed",), (Setting(Of.MODE, "暖房"),))]
    assert read("暖房を消して") == [(Act.OFF, ("climate.living",), ())]
    assert read("暖房を消して", room="") == [(Act.OFF, ("climate.living",), ())]


def test_music_goes_on_if_there_is_any() -> None:
    assert read("音楽をかけて") == [(Act.PLAY, ("media_player.speaker",), ())]
    assert read("音楽をかけて", media_player__speaker="off") == []


@pytest.mark.parametrize("text", ["次の曲にして", "曲を飛ばして", "音楽を止めて", "曲を止めて"])
def test_buttons_are_for_what_plays(text: str) -> None:
    """If nothing in the home does, the computer is meant."""
    found = read(text, media_player__speaker="playing", media_player__tv="off")
    assert [things for _, things, _ in found] == [("media_player.speaker",)]
    assert read(text, media_player__speaker="off", media_player__tv="off") == []


@pytest.mark.parametrize(
    "text",
    [
        "電気を消さないで",
        "電気を消してって言ったのに",
        "電気を消してから寝る",
        "電気代を教えて",
        "電気をつけたまま寝ちゃった",
        "電気ってどうやって作るの",
        "10分後に電気を消して",
        "7時になったらエアコンをつけて",
        "雨が降ったら窓を閉めて",
        "電気を消してもいい？",
        "映画モードって何",
        "映画を見よう",
        "鍵となる人物は誰",
        "カーテンを買って",
        "エアコンの掃除の仕方を教えて",
        "寝る準備をしなきゃ",
        "テレビを見ながら勉強してもいいかな",
        "消して",
        "つけて",
        "全部消して",
        "リビング",
        "寝室も",
        "止めて",
        "今日は寒いね",
        "窓の外が暗い",
        "開けて",
        "20",
        "はい",
        "",
        "。",
        "友達の家の電気が消えてた",
        "赤と青を混ぜると何色",
        "部屋を片付けて",
        "ドアを開けっぱなしにして",
        "パソコンの音量を下げて",
        "パソコンを起動して",
        "昨日電気消した",
        "調べて",
        "教えて",
        "確認して",
    ],
)
def test_what_is_not_clear_is_left_to_the_expert(text: str) -> None:
    assert read(text) == []


def test_two_things_in_one_breath() -> None:
    assert read("電気を消してテレビをつけて") == [
        (Act.OFF, LIVING, ()),
        (Act.ON, ("media_player.tv",), ()),
    ]
    assert read("エアコンをつけて26度にして") == [
        (Act.ON, ("climate.living",), ()),
        (Act.SET, ("climate.living",), (Setting(WARM, 26),)),
    ]
    assert read("リビングの電気と寝室のエアコンを消して") == [
        (Act.OFF, LIVING, ()),
        (Act.OFF, ("climate.bed",), ()),
    ]
    assert read("電気とテレビを消して") == [(Act.OFF, (*LIVING, "media_player.tv"), ())]


def test_which_room_is_asked_if_it_makes_a_difference() -> None:
    house = home()
    reader = Reader(lambda: house)
    with pytest.raises(Unclear, match=r"^どの部屋の照明ですか。$"):
        reader.read("電気をつけて")
    (wish,) = reader.read("寝室")
    assert (wish.act, [t.id for t in wish.things], wish.called) == (Act.ON, ["light.bed"], "寝室の電気")
    with pytest.raises(Unclear):
        reader.read("電気をつけて")
    (wish,) = reader.read("全部")
    assert len(wish.things) == 5
    # The question is gone once something else has been said.
    with pytest.raises(Unclear):
        reader.read("電気をつけて")
    assert reader.read("今日は寒いね") == []
    assert reader.read("寝室") == []


def test_the_only_one_that_is_on_is_meant() -> None:
    assert read("電気を消して", room="", light__kitchen="off") == [(Act.OFF, ("light.ceiling",), ())]


def test_what_follows_is_about_the_same() -> None:
    house = home()
    reader = Reader(lambda: house, "リビング")
    reader.read("寝室の電気をつけて")
    (wish,) = reader.read("もう少し明るくして")
    assert (wish.called, [t.id for t in wish.things]) == ("寝室の電気", ["light.bed"])
    (wish,) = reader.read("やっぱり消して")
    assert (wish.act, [t.id for t in wish.things]) == (Act.OFF, ["light.bed"])
    (wish,) = reader.read("リビングも")
    assert (wish.act, [t.id for t in wish.things]) == (Act.OFF, list(LIVING))
    reader.forget()
    assert reader.read("寝室も") == []


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("書斎の電気を消して", "書斎には、照明がありません。"),
        ("キッチンの電気を明るくして", "キッチンの電気は、明るさを変えられません。"),
        ("寝室の電気を赤にして", "寝室の電気は、色を変えられません。"),
        ("雨戸を閉めて", "シャッターは、つながっていません。"),
        ("テレビの次の曲", "リビングのテレビは、曲を送ることができません。"),
    ],
)
def test_what_is_not_there_is_said(text: str, said: str) -> None:
    house = home()
    house.things.pop("cover.bed")
    with pytest.raises(NotThere) as error:
        Reader(lambda: house, "リビング").read(text)
    assert str(error.value) == said


@pytest.mark.parametrize(
    ("text", "things", "about", "whether"),
    [
        ("部屋の温度は？", ("sensor.living_temperature",), Measure.TEMPERATURE, False),
        ("寝室の温度は", ("climate.bed",), Measure.TEMPERATURE, False),
        ("室温を教えて", ("sensor.living_temperature",), Measure.TEMPERATURE, False),
        ("リビングの湿度は何%", ("sensor.living_humidity",), Measure.HUMIDITY, False),
        ("今の消費電力は？", ("sensor.power",), Measure.POWER, False),
        ("玄関の状態は？", ("binary_sensor.door", "light.entrance", "lock.entrance"), None, False),
        ("玄関の鍵は閉まってる？", ("lock.entrance",), Act.LOCK, True),
        ("鍵かかってる？", ("lock.entrance",), Act.LOCK, True),
        ("鍵閉めたっけ", ("lock.entrance",), Act.LOCK, True),
        ("リビングの電気ついてる？", LIVING, Act.ON, True),
        ("寝室の窓は開いてますか", ("binary_sensor.window",), Act.OPEN, True),
        ("窓は全部閉まってる？", ("binary_sensor.kitchen_window", "binary_sensor.window"), Act.CLOSE, True),
        ("エアコンは何度？", ("climate.bed", "climate.living"), None, False),
        ("電気の消し忘れない？", None, Act.ON, True),
        ("カーテンの様子は", ("cover.living",), None, False),
    ],
)
def test_questions_about_the_home(
    text: str, things: tuple[str, ...] | None, about: object, whether: bool
) -> None:
    house = home()
    (wish,) = Reader(lambda: house, "リビング").read(text)
    assert (wish.act, wish.about, wish.whether) == (Act.LOOK, about, whether)
    if things is not None:
        assert tuple(sorted(thing.id for thing in wish.things)) == things


def test_the_expert_finds_things_by_their_names() -> None:
    house = home()
    reader = Reader(lambda: house, "リビング")
    wish = reader.find("寝室の照明", Act.ON)
    assert wish and [t.id for t in wish.things] == ["light.bed"]
    wish = reader.find("クリスマスツリー", Act.ON)
    assert wish and wish.called == "リビングのクリスマスツリー"
    assert reader.find("お風呂の宇宙船", Act.ON) is None


def test_a_thing_goes_by_all_its_names() -> None:
    states = {
        "light.one": {"state": "on", "attributes": {"friendly_name": "Ceiling Lights 居間の明かり"}},
        "light.two": {"state": "on", "attributes": {"friendly_name": "Desk Lamp"}},
    }
    entities: list[dict[str, object]] = [
        {
            "entity_id": "light.one",
            "device_id": "1",
            "name": "居間の明かり",
            "aliases": [None, "大きいライト"],
        },
        {"entity_id": "light.two", "device_id": "2", "name": None, "original_name": None},
    ]
    devices = [
        {"id": "1", "name": "Ceiling Lights", "area_id": "living"},
        {"id": "2", "name": "Desk Lamp", "name_by_user": "机のランプ", "area_id": "study"},
    ]
    house = build(AREAS, devices, entities, states, states)
    reader = Reader(lambda: house)
    for text, called in (
        ("居間の明かりを消して", "居間の明かり"),
        ("大きいライトを消して", "居間の明かり"),
        ("机のランプを消して", "書斎のDesk Lamp"),
        ("Desk Lampを消して", "書斎のDesk Lamp"),
    ):
        (wish,) = reader.read(text)
        assert (wish.act, wish.called) == (Act.OFF, called)
