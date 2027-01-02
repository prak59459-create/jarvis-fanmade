"""What the README promises: every example in it goes where it says, while all the hands of JARVIS are there at once."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from a_computer import APPS, Played, pc
from a_home import NOTICES, THINGS, HomeAssistant
from conftest import StubServer
from test_app import Silent

from jarvis.app import App
from jarvis.config import HomeConfig, PcConfig, WeatherConfig, load
from jarvis.core import instant, router
from jarvis.core.hands import CannotDo, Leave

__all__ = ["pc"]

README = Path(__file__).parents[1] / "README.md"

# Where a text goes, and the examples for it. A deed is told by what is written down of it, and for the experts it is
# the kind of work, whom they are to ask, and one of the tools that they get.
EXAMPLES: dict[str, tuple[str, ...]] = {
    "at once": (
        *(
            "今何時",
            "今日は何日",
            "今日は何曜日",
            "おはよう",
            "ただいま",
            "ありがとう",
            "なるほど",
        ),
        *(
            "ストップ",
            "静かにして",
            "止めて",
            "やめて",
            "もういい",
            "もう一度言って",
            "なんて言った",
            "待機して",
            "またね",
        ),
    ),
    "switch groq": ("これからはグロックで答えて",),
    "switch local": ("ローカルに戻して",),
    "switch auto": ("おまかせに戻して",),
    "switch never outside": ("クラウドは使わないで",),
    "switch without asking": ("これからは確認しないで",),
    # Alarms and whatever waits for its time
    "does 3分のタイマーをセットする": ("3分タイマー",),
    "does 10秒のタイマーをセットする": ("10秒タイマー",),
    "does 「パスタ」のタイマーをセットする": ("パスタのタイマーを8分で",),
    "7時のアラームをセットする": ("平日の7時に起こして",),
    "6時のアラームをセットする": ("明日は早いから、6時に起こして",),
    "「10時から会議がある」のお知らせをセットする": ("10時から会議があるから、10分前に教えて",),
    "「薬を飲む」のお知らせをセットする": ("10分後に薬を飲むように言って",),
    "「ゴミを出す」のお知らせをセットする": ("明日の10時にゴミを出すって教えて",),
    "にリビングの電気を消す）": ("30分後に電気を消して",),
    "にリビングの電気をつける）": ("日の入りに電気をつけて",),
    "にパソコンをシャットダウンする） and asks": ("1時間後にシャットダウンして",),
    "does 予約する（雨が降ってきたら、お知らせ）": ("雨が降ってきたら教えて",),
    "does 予約する（玄関のドアが開いたら、お知らせ）": ("玄関のドアが開いたら教えて",),
    "does 予約する（ゲームを始めたら、リビングの電気を明るさ−25%にする）": (
        "ゲームを始めたら電気を暗くして",
    ),
    "does 予約する（帰ってきたら、リビングの電気をつける）": ("帰ってきたら電気をつけて",),
    "does 予約を確認する": (
        "予約を見せて",
        "タイマーを3分延ばして",
        "アラームを6時半に変えて",
        "明日のアラームは鳴らさないで",
    ),
    "gets schedule": ("1時間だけエアコンを24度にして",),
    "gets unschedule": ("22時の予約を取り消して",),
    # The memory
    "does 覚える": ("妹の誕生日は5月3日、覚えておいて", "コーヒーはブラックが好きだから覚えておいて"),
    "does 話し方を覚える": (
        *("これからは僕をボスと呼んで", "これからは短く答えて", "関西弁で話して", "話し方を元に戻して"),
    ),
    "does 覚えていることを確認する": ("私について何を覚えてる？",),
    "does 全部忘れる and asks": ("全部忘れて",),
    "says 最近覚えたことはありません": ("今のは忘れて",),
    "says それについては、何も覚えていません": ("コーヒーのことは忘れて",),
    "gets recall": (
        "この前話した店の名前なんだっけ",
        "猫の名前を覚えてる？",
        "昨日調べてもらったことをもう一回教えて",
    ),
    # Who talks to whom
    "does 今していることを答える": ("今何してる",),
    "does 自分からは話しかけない": ("今日は話しかけないで", "1時間話しかけないで"),
    "says 元に戻せる操作がありません": ("元に戻して",),
    "does 予定を見る": ("明日の予定は？",),
    # The computer
    "does メモ帳を開く": ("メモ帳を開いて",),
    "does Google Chromeを前に出す": ("Chromeを前に出して",),
    "does Discordの音量を下げる": ("ディスコードの音量を下げて",),
    "does パソコンの音量を30%にする": ("パソコンの音量を30にして",),
    "does 再生中の曲を調べる": ("今流れてる曲は何？",),
    "does YouTubeで「猫の動画」を検索する": ("ユーチューブで猫の動画を検索して",),
    "does 新しいタブ": ("新しいタブを開いて",),
    "does パソコンの状態を見る": (
        *("パソコンの調子はどう？", "一番メモリを使ってるアプリは？", "ネットにつながってる？"),
    ),
    "does 画面をロックする": ("画面をロックして",),
    "does スクリーンショットを撮る": ("スクショ撮って",),
    "does ダークモードにする and asks": ("ダークモードにして",),
    "gets open_app": ("ゲームを強制終了して",),
    "gets read_page": ("今見てるページを要約して",),
    "gets tidy_folder": ("ダウンロードを整理して",),
    "gets find_files": (
        *("請求書のPDFはどこ？", "会議のメモを読んで、決まったことを教えて"),
        "賃貸の契約書に、解約は何か月前までって書いてある？",
    ),
    "gets busy_programs": ("なんか重いんだけど",),
    "gets network_state": ("ネットがすぐ切れる",),
    "gets read_errors": ("最近のエラーを調べて",),
    "gets run_command": ("テストを実行して、失敗していたら直して", "PythonでCSVを読み込むコードを書いて"),
    "gets git_state": ("Gitの変更を見て",),
    # The home. A television is on in the living room, and music in the bedroom.
    "does リビングの電気を消す": ("リビングの電気を消して",),
    "does リビングの電気をつける": ("電気をつけて",),
    "does 寝室の電気を消す": ("寝室の電気を消して",),
    "does リビングと寝室の電気を消す": ("リビングと寝室の電気を消して",),
    "does リビングの電気を消す、リビングのテレビをつける": ("電気を消してテレビをつけて",),
    "does リビングの電気を明るさ50%にする": ("電気を半分の明るさにして",),
    "does リビングの電気を明るさ+10%にする": ("もう少し明るくして",),
    "does リビングのエアコンを26度にする": ("エアコンを26度にして",),
    "does リビングのエアコンを冷房にする": ("暑いから冷房をつけて",),
    "does リビングのカーテンを開き具合50%にする": ("カーテンを半分開けて",),
    "does リビングのテレビを音量−10にする": ("音量を下げて",),
    "does リビングのテレビを音量30にする": ("音量を30にして",),
    "does 寝室のスピーカーの曲を次に進める": ("次の曲にして",),
    "does リビングのセンサーを確認する": ("部屋の温度は？",),
    "does 玄関の鍵を確認する": ("玄関の鍵は閉まってる？", "玄関の鍵かかってる？"),
    "does 電気を確認する": ("電気の消し忘れない？",),
    "does 映画モードを実行する": ("映画モードにして",),
    # The experts
    "TALK": (
        *(
            "眠れないときはどうしたらいい",
            "富士山の高さを教えて",
            "日本の歴史を詳しく説明して",
            "どうすれば早起きできる",
        ),
        *(
            "自転車のパンクの直し方を教えて",
            "エアコンの除湿と冷房はどう違うの",
            "週末に家でできる遊びを三つ考えて",
        ),
        *("それはどうして", "もっと詳しく", "疲れたなあ", "お腹すいた"),
    ),
    "REASON": (
        *("8人で23400円を割り勘にすると、1人いくら", "12800円の商品が3割引になると、いくらで買えますか"),
        "クリスマスまで何日",
    ),
    "WRITE": (
        *(
            "友達の誕生日に送るメッセージを考えて",
            "先生に面談の時間を変えてもらうメールを書いて",
            "桃太郎を三行で要約して",
        ),
        *(
            "明日は休みます、を英語にして",
            "この文を敬語に直して、明日行けなくなった",
            "もっと短くして",
            "続きを書いて",
        ),
    ),
    "SEARCH": (
        "今日の主なニュースを教えて",
        "調べて",
        "日経平均は今いくら",
        "ネットで近所の図書館の休館日を調べて",
    ),
    "SEARCH thoroughly": ("家庭用の蓄電池を詳しく調べて", "詳しく調べて"),
    "SEARCH, WRITE": ("今日のニュースを調べて、あと俳句を一句作って",),
    "TALK by gemini": ("ジェミニに聞いて、空はなぜ青いの", "ジェミニはどう思う", "ジェミニに聞いて"),
    "WRITE by groq": ("グロックで俳句を作って",),
    "TALK by openrouter": ("オープンルーターに聞いて",),
    "TALK by local": ("ローカルで答えて、日本で二番目に高い山は",),
    "TALK by cloud": ("みんなに聞いて、犬と猫はどっちが飼いやすい",),
    "TALK by cloud thoroughly": ("みんなで話し合って、猫を飼うのはあり？",),
}


def taken(app: App, said: str) -> str:
    """Where a text goes, in the order in which `Core` asks."""
    hands, text = app._gateway, instant.tidy(said)
    if instant.match(said):
        return "at once"
    if (wish := router.switch(text)) and not router.leaves_open_what(text):
        return f"switch {' '.join(wish)}"
    try:
        deed = hands.grasp(text)
    except CannotDo as why:
        return f"says {why}"
    if deed:
        return f"does {deed.what}{' and asks' if deed.leave is Leave.ASK else ''}"
    if hands.concerns(text):
        return f"gets {' '.join(tool.name for tool in hands.tools(text))}"
    routes = router.split(text)
    who = f" by {' '.join(routes[0].ask)}" if routes[0].ask else ""
    return (
        f"{', '.join(route.job.name for route in routes)}{who}{' thoroughly' if routes[0].thorough else ''}"
    )


def fits(went: str, to: str) -> bool:
    if to.startswith("gets "):
        return went.startswith("gets ") and to.removeprefix("gets ") in went.split()
    return (
        went == to
        or (to.startswith("says ") and went.startswith(to))
        or (went.startswith("does ") and went.endswith(to))
    )


async def test_every_example_goes_where_it_says(
    ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch, pc: Played
) -> None:
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
    monkeypatch.setattr("jarvis.app.ON_WINDOWS", True)
    readme = README.read_text(encoding="utf-8")
    for program, maker in (("chrome", "Google Chrome"), ("Discord", "Discord")):
        pc.opens(program, maker)
    async with HomeAssistant({**THINGS, **NOTICES}).running() as ha:
        config = replace(load(), home=HomeConfig(ha.url, "リビング"), pc=PcConfig((str(home),)))
        app = App(replace(config, weather=WeatherConfig("東京都千代田区")), voice=False, screen=Silent)
        app.computer.apps._look = lambda script: [{"Name": name, "AppID": id} for name, id in APPS.items()]
        running = asyncio.create_task(app.run())
        async with asyncio.timeout(20):
            while not (app.house and app.house.things and app.computer.apps.all):
                await asyncio.sleep(0.01)
        wrong = []
        for to, examples in EXAMPLES.items():
            for example in examples:
                assert f"「{example}」" in readme, f"{example} is no longer in the README"
                went = taken(app, example)
                if not fits(went, to):
                    wrong.append(f"{example}: {went}, and not {to}")
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    assert not wrong, "\n".join(wrong)
