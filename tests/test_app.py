"""The program as a whole, started the way the user starts it, with stand-ins for Ollama and VOICEVOX."""

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from a_computer import APPS, Played, pc
from a_home import NOTICES, THINGS, HomeAssistant
from conftest import Cloud, StubServer, events
from test_ipad import Ipad, unlocked
from websockets.asyncio.client import connect

from jarvis import places, system, team, weather
from jarvis.app import App
from jarvis.config import (
    AllowConfig,
    Config,
    HomeConfig,
    IpadConfig,
    PcConfig,
    SuggestConfig,
    WeatherConfig,
    load,
)
from jarvis.core.cloud import GROQ, Provider
from jarvis.core.events import Aside, Event, EventBus, JarvisSaid, Problem
from jarvis.core.hands import CannotDo
from jarvis.home.link import Status
from jarvis.pc import presence
from jarvis.voice.sound import Samples
from jarvis.voice.stt import Transcript

__all__ = ["pc"]

END = {"message": {"content": ""}, "done": True}


@pytest.fixture(autouse=True)
def no_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is done to the one on which these tests run."""
    monkeypatch.setattr("jarvis.app.ON_WINDOWS", False)


def said(*pieces: str) -> list[dict[str, Any]]:
    return [*({"message": {"content": piece}, "done": False} for piece in pieces), END]


def chat(request: dict[str, Any]) -> Any:
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = request["messages"][-1]["content"]
    if request["model"] == "small":
        return said("寒い", "ですね。") if "寒い" in asked else said("@")
    return [0.2, *said("391", "です。")]


@pytest.fixture
def ollama(stub: StubServer, home: Path) -> StubServer:
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {} if request["model"] == "small" else (404, {"error": "none"}),
    }
    (home / "config.toml").write_text(
        f'ollama_url = "{stub.url}"\n[quick]\nmodel = "small"\ntimeout = 10\n[expert]\nmodel = "big"\n'
        '[voice]\nurl = "http://127.0.0.1:9"\n',
        encoding="utf-8",
    )
    return stub


def run(home: Path, *arguments: str, typed: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "jarvis", *arguments],
        input=typed,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        env={**os.environ, "JARVIS_HOME": str(home), "PYTHONUTF8": "1", "LOCALAPPDATA": str(home)},
    )


def test_a_typed_conversation(ollama: StubServer, home: Path) -> None:
    done = run(home, "--console", "--text", typed="おはよう\n今日は寒いね\n17かける23は？\n")
    assert done.stderr == ""
    assert done.returncode == 0
    lines = done.stdout.splitlines()
    for line in (
        "JARVIS  起動しました。ご用件をどうぞ。",
        "あなた  おはよう",
        "JARVIS  おはようございます。",
        "JARVIS  寒いですね。",
        "JARVIS  計算します。",
        "JARVIS  391です。",
    ):
        assert line in lines
    assert lines.index("JARVIS  計算します。") < lines.index("JARVIS  391です。")

    requests = [request for path, request in ollama.requests if path == "/api/chat"]
    # The first thing is to load the quick model; the last is to give the memory back.
    assert (requests[0]["model"], requests[0]["messages"]) == ("small", [])
    assert {r["model"] for r in requests if r["keep_alive"] == 0} == {"small", "big"}
    assert all(r["options"]["num_gpu"] == 0 for r in requests if r["model"] == "small")
    assert "first reply after" in (home / "data" / "logs" / "jarvis.log").read_text(encoding="utf-8")
    # How long it took is known later as well, but not what it was about.
    noted = (home / "data" / "logs" / "waits.csv").read_text(encoding="utf-8")
    assert [line.split(",")[1:3] for line in noted.splitlines()[1:]] == [
        ["start", "jarvis"],
        ["first reply", "instant"],
        ["first reply", "quick"],
        ["first reply", "instant"],
        ["answer", "expert"],
    ]


def test_without_ollama_it_still_starts_and_says_why(home: Path) -> None:
    (home / "config.toml").write_text('ollama_url = "http://127.0.0.1:9"\n', encoding="utf-8")
    environment = {
        **os.environ,
        "JARVIS_HOME": str(home),
        "PYTHONUTF8": "1",
        "LOCALAPPDATA": str(home),
        "PATH": "",
    }
    done = subprocess.run(
        [sys.executable, "-m", "jarvis", "--console", "--text"],
        input="おはよう\n17かける23は？\n",
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        env=environment,
    )
    assert done.returncode == 0
    assert "[!] Ollama が入っていません。「準備と点検」（setup.bat）で入れてください。" in done.stdout
    assert "JARVIS  おはようございます。" in done.stdout
    # Nothing was started, so nothing may be promised.
    assert "計算します。" not in done.stdout
    assert "考えるためのモデルにつながりませんでした。" in done.stdout


def test_a_mistake_in_the_settings_is_explained(home: Path) -> None:
    (home / "config.toml").write_text("[quick]\nthreads = 0\n", encoding="utf-8")
    done = run(home, "--console", "--text")
    assert done.returncode == 1
    assert "quick.threads は 1 から 64" in done.stderr
    assert "Traceback" not in done.stderr


def test_doctor_names_what_is_missing(ollama: StubServer, home: Path) -> None:
    done = run(home, "doctor")
    assert done.returncode == 1
    assert "[OK] Ollama: 0.40.26" in done.stdout
    assert "[OK] 即答用のモデル: small" in done.stdout
    assert "[NG] 本格処理用のモデル: big がありません" in done.stdout
    assert "[NG] VOICEVOX: 入っていません" in done.stdout
    assert "[NG] 音声認識のモデル" in done.stdout
    assert "Traceback" not in done.stderr


# Inside this process, so that the AI services can be played too


class Typing:
    """Somebody who types the next line once everything before it has been dealt with."""

    def __init__(self, app: App, *lines: str) -> None:
        self._app, self._lines = app, list(lines)

    def isatty(self) -> bool:
        return False

    def readline(self) -> str:
        app = self._app
        ends = time.monotonic() + 10
        while time.monotonic() < ends and (app._replies or app._core.tasks.active or self._switching()):
            time.sleep(0.01)
        return self._lines.pop(0) + "\n" if self._lines else ""

    def _switching(self) -> bool:
        return any(job.get_name() == "モデルの切り替え" for job in tuple(self._app._jobs))


async def converse(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], cloud: Cloud, *lines: str
) -> list[str]:
    async def connect(at_end: Any, config: Config) -> dict[Provider, httpx.AsyncClient]:
        return cloud.services

    monkeypatch.setattr(team, "connect", connect)
    app = App(load(), voice=False)
    monkeypatch.setattr("sys.stdin", Typing(app, *lines))
    await app.run()
    return capsys.readouterr().out.splitlines()


async def test_services_that_are_there_are_used(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    page = {"url_citation": {"url": "https://example.com/", "title": "天気の例"}}
    cloud.answers(GROQ, events({"choices": [{"delta": {"annotations": [page]}}]}, "晴れです。"))
    lines = await converse(
        monkeypatch,
        capsys,
        cloud,
        "今日の東京の天気を教えて",
        "/usage",
        "/model gemini",
        "/model groq",
        "/model",
    )
    asked = lines.index("        Groq で調べています…")
    assert lines.index("JARVIS（Groq）  晴れです。") > asked
    assert "        出典: 天気の例  https://example.com/" in lines
    assert any(line.startswith("今日クラウドの AI に送った回数: Groq 1 回、Gemini 0 回") for line in lines)
    assert "[!] Gemini を使うには、設定の「クラウド」でAPIキーを登録してください。" in lines
    assert lines.count("最初に答えるのは: Groq") == 2
    assert "切り替えるには /model と名前を入力します（local, cloud, groq、または Ollama のモデル名）" in lines


async def test_another_model_on_the_gpu(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ollama.routes["POST /api/show"] = lambda r: (404, {"error": "none"}) if r["model"] == "absent" else {}
    lines = await converse(
        monkeypatch, capsys, cloud, "/model absent", "/model big", "/model other", "17かける23は？"
    )
    assert (
        "[!] absent は入っていません。設定の「AI」で選んで、「準備と点検」（setup.bat）で入れてください。"
        in lines
    )
    assert "big をもう使っています。" in lines
    assert any(line.startswith("other に切り替えました（") for line in lines)
    assert "JARVIS  391です。" in lines
    requests = [r for path, r in ollama.requests if path == "/api/chat"]
    asked = [r["model"] for r in requests if r["messages"]]
    assert asked == ["other"]
    freed = [r["model"] for r in requests if r["keep_alive"] == 0]
    assert freed == ["big", "small", "other"]


async def test_a_model_that_does_not_load_is_not_kept(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(request: dict[str, Any]) -> Any:
        if request["model"] == "broken":
            return 500, {"error": "not enough memory"}
        # Nobody has downloaded the model from the settings.
        return (404, {"error": "none"}) if request["model"] == "big" else chat(request)

    ollama.routes |= {"POST /api/chat": answer, "POST /api/show": lambda request: {}}
    lines = await converse(monkeypatch, capsys, cloud, "/model broken", "/model", "/model other", "/model")
    assert "[!] broken を読み込めません: broken: 500 not enough memory" in lines
    assert [line for line in lines if line.startswith("手元のモデル: ")] == [
        "手元のモデル: big",
        "手元のモデル: other",
    ]


class Silent:
    """A screen on which nothing is shown."""

    help = ""
    interactive = True

    def __init__(self, bus: EventBus) -> None:
        pass

    def note(self, text: str, *, passing: bool = False) -> None:
        pass

    async def lines(self) -> AsyncGenerator[str]:
        await asyncio.Event().wait()
        yield ""


async def test_jarvis_on_the_ipad(
    ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("JARVIS_IPAD_CODE", "ABCDE")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    settings = replace(load(), ipad=IpadConfig(True, port))
    app = App(settings, voice=False, screen=Silent)
    running = asyncio.create_task(app.run())
    async with asyncio.timeout(20):
        while not hasattr(app._door, "port"):
            await asyncio.sleep(0.01)
        async with connect(f"wss://127.0.0.1:{port}/", ssl=unlocked("ABCDE"), proxy=None) as link:
            ipad = Ipad(link)
            assert (await ipad.next("experts"))["here"] == "big"
            await ipad.wants(say="17かける23は？")
            assert (await ipad.next("tasks"))[0]["title"] == "17かける23は?"
            await shows(ipad, "計算します。")
            await shows(ipad, "391です。")
            load_now = await ipad.next("computer")
            assert load_now["memory_total"] > load_now["memory"] > 0
            assert load_now["gpu"] is None or load_now["gpu"]["memory_total"]
            # Without a microphone nothing can be heard either.
            app.listen(np.zeros(16000, np.float32))
            await shows(ipad, "音声認識を使えない")
            app._stt = Reader("おはよう")
            app.listen(np.zeros(16000, np.float32))
            await shows(ipad, "おはよう")
            await shows(ipad, "おはようございます。")
            app._stt = Reader("")
            app.listen(np.zeros(16000, np.float32))
            await shows(ipad, "聞き取れませんでした")
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    assert "stopped" not in caplog.text


async def test_what_stops_by_mistake_begins_again(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("jarvis.app._BEGINS_AGAIN", (0.01, 0.02))
    app = App(Config(), voice=False, screen=Silent)
    told: list[str] = []
    monkeypatch.setattr(app, "_tell", told.append)
    runs = 0

    async def work() -> None:
        nonlocal runs
        runs += 1
        if runs < 5:
            raise ValueError("a mistake")

    async with asyncio.timeout(5):
        await app._keep(work, "記憶の整理")
    assert runs == 5
    # Once is enough to know that something is wrong.
    assert told == ["記憶の整理が止まったので、やり直しています: a mistake（詳しくは data/logs/jarvis.log）"]
    assert caplog.text.count("Traceback") == 4


async def test_a_port_that_is_taken(ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_IPAD_CODE", "ABCDE")
    monkeypatch.setattr("jarvis.app._TRIES_THE_DOOR", 0.05)
    app = App(load(), voice=False, screen=Silent)
    told: list[str] = []
    monkeypatch.setattr(app, "_tell", told.append)
    async with asyncio.timeout(10):
        with socket.create_server(("", 0)) as taken:
            port = taken.getsockname()[1]
            app.let_ipad_in(IpadConfig(True, port))
            while not told:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.2)
        assert len(told) == 1 and f"ポート {port} を開けない" in told[0]
        # Now it is free.
        while not hasattr(app._door, "port"):
            await asyncio.sleep(0.01)
    app.let_ipad_in(IpadConfig(False))
    await asyncio.sleep(0.05)
    assert app._open_door is None


async def shows(ipad: Ipad, text: str) -> None:
    """Waits until this comes up in the conversation."""
    while text not in (await ipad.next("entry"))["parts"][0]["text"]:
        pass


class Reader:
    """Reads the same from every sound."""

    def __init__(self, text: str) -> None:
        self._text = text

    def transcribe(self, sound: Samples) -> Transcript:
        return Transcript(self._text)


async def test_the_weather_goes_to_the_ipad(
    ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[places.Place] = []

    async def forecast(http: httpx.AsyncClient, place: places.Place) -> weather.Weather:
        asked.append(place)
        if len(asked) == 1:
            raise weather.WeatherError("not yet")
        day = weather.Day(61, 9.5, 2.0, 80)
        return weather.Weather(place.name, 3, 7.4, day, day)

    monkeypatch.setattr(weather, "forecast", forecast)
    monkeypatch.setattr("jarvis.app._NEXT_TRY", 0.01)
    app = App(replace(load(), weather=WeatherConfig("札幌")), voice=False, screen=Silent)
    running = asyncio.create_task(app.run())
    async with asyncio.timeout(20):
        while "weather" not in app._door._board.everything():
            await asyncio.sleep(0.01)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    shown = app._door._board.everything()["weather"]
    assert [place.name for place in asked] == ["北海道 札幌市"] * 2
    assert (shown["place"], shown["words"], shown["temperature"]) == ("北海道 札幌市", "くもり", 7.4)
    assert shown["tomorrow"] == {"code": 61, "high": 9.5, "low": 2.0, "rain": 80, "words": "弱い雨"}


async def test_the_user_is_told_when_the_gpu_is_full(
    ollama: StubServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked = []

    def resident(query: object) -> object:
        looked.append(query)
        return {"models": [{"name": "big", "size": 100, "size_vram": 60}]}

    ollama.routes["GET /api/ps"] = resident
    monkeypatch.setattr(system, "gpu", lambda: system.Gpu("GPU", "1", 8000, 7900))
    monkeypatch.setattr("jarvis.app._HEARTBEAT", 0.01)
    app = App(load(), voice=False, screen=Silent)
    problems: list[str] = []
    app._bus.subscribe(lambda event: problems.append(event.text) if isinstance(event, Problem) else None)
    running = asyncio.create_task(app.run())
    async with asyncio.timeout(20):
        while len(looked) < 4:
            await asyncio.sleep(0.01)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    assert sum("GPU のメモリが足りず" in problem for problem in problems) == 1


async def test_the_home_can_be_typed_too(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def nobody(at_end: Any, config: Config) -> dict[Provider, httpx.AsyncClient]:
        return {}

    async def say(line: str, answer: str) -> str:
        """Types it, and waits for the answer. Returns all that was shown since."""
        capsys.readouterr()
        typed.put_nowait(line)
        shown = ""
        async with asyncio.timeout(10):
            while answer not in shown:
                await asyncio.sleep(0.01)
                shown += capsys.readouterr().out
        return shown

    async def lines(console: Any) -> AsyncGenerator[str]:
        while True:
            yield await typed.get()

    typed: asyncio.Queue[str] = asyncio.Queue()
    monkeypatch.setattr(team, "connect", nobody)
    monkeypatch.setattr("jarvis.console.Console.lines", lines)
    app = App(load(), voice=False)
    running = asyncio.create_task(app.run())
    await say("/home", "まだつながっていません")
    await say("/mcp", "足した道具はありません")
    assert "/undo [番号]" in await say("/help", "/quit")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
    async with HomeAssistant().running() as ha:
        app.connect_home(HomeConfig(ha.url, "リビング"))
        async with asyncio.timeout(10):
            while not (app.house and app.house.things):
                await asyncio.sleep(0.01)
        assert "エアコン" in await say("/home", "玄関")
        await say("/record", "まだ何もしていません。")
        await say("/undo", "元に戻せる操作がありません。")
        await say("寝室の電気をつけて", "寝室の電気をつけました。")
        assert "✓ 寝室の電気をつける  /undo で戻せます" in await say("/record", "寝室の電気をつける")
        await say("/undo x", "番号は /record で見られます")
        typed.put_nowait("/undo")
        async with asyncio.timeout(10):
            while ha.states["light.bed"]["state"] == "on":
                await asyncio.sleep(0.01)
        await say("/undo 99", "もう元に戻せません")
        assert "家電: 確認しない（auto）  選べる値: auto / ask / never" in await say(
            "/allow", "/allow home ask"
        )
        await say("/allow locks auto", "allow.locks に使えるのは ask, never")
        assert "家電: 毎回確認する（ask）" in await say("/allow home ask", "変えるには")
        assert load().allow.home == "ask"
        await say("寝室の電気をつけて", "よろしいですか")
        await say("いいえ", "やめ")
        assert ha.states["light.bed"]["state"] == "off"
    typed.put_nowait("/quit")
    await running


async def test_what_is_kept_and_what_is_to_come_can_be_typed_too(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = await converse(
        *(monkeypatch, capsys, cloud),
        *("/timer", "/timer 平日の7時に起こして", "/timer パスタのタイマーを8分で", "/timer いい感じにして"),
        *("/pause 1", "/timer", "/pause 1", "/cancel 2", "/cancel 2", "/cancel x", "/pause 9", "/undo"),
        *("/memory", "猫の名前はモモって覚えて", "これからは敬語を使わないで", "/memory", "/memory 猫"),
        *("/forget 1", "/forget 1", "/forget", "/history", "17かける23は？", "/history", "/history 1"),
        "/history 7",
    )
    said = "\n".join(lines)
    for answer in (
        *("予約はありません（足すには、例: /timer", "平日の7時に、アラームを鳴らします。"),
        *("「パスタ」のタイマーを、8分で始めました。", "いつ何をするのか、分かりませんでした。"),
        *("平日の7時のアラームを、止めておきます。", "1  平日の7時のアラーム（止めています）"),
        *("2  「パスタ」のタイマー（あと", "平日の7時のアラームを、また使います。"),
        *("「パスタ」のタイマーを取り消しました。", "その予約は、もうありません。"),
        *("番号は /timer で見られます（例: /cancel 3）", "番号は /timer で見られます（例: /pause 3）"),
        *("元に戻しました。", "何も覚えていません", "1  猫の名前はモモ", "［話し方］敬語を使わず"),
        *("それは、もう忘れています。", "番号は /memory で見られます（例: /forget 5）"),
        *("まだ何も頼まれていません。", "✓ 17かける23は?（big、1秒）", "番号は /history で見られます"),
    ):
        assert answer in said
    assert "\n17かける23は?\n\n391です。\n" in said


async def test_the_computer(
    ollama: StubServer,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    pc: Played,
) -> None:
    """From the settings to the apps and files, and back again."""
    monkeypatch.setattr("jarvis.app.ON_WINDOWS", True)
    monkeypatch.setattr("jarvis.pc.desk.programs", lambda said: ["notepad.exe"])
    work = tmp_path_factory.mktemp("work")
    (work / "メモ.txt").write_text("大事", encoding="utf-8")
    app = App(load(), voice=False, screen=Silent)
    app.computer.apps._look = lambda script: [{"Name": name, "AppID": id} for name, id in APPS.items()]
    happened: list[Event] = []
    app._bus.subscribe(happened.append)

    async def hears(text: str) -> None:
        async with asyncio.timeout(10):
            while text not in [event.text for event in happened if isinstance(event, JarvisSaid)]:
                await asyncio.sleep(0.01)
        happened.clear()

    running = asyncio.create_task(app.run())
    await hears("起動しました。ご用件をどうぞ。")
    while not app.computer.apps.all:
        await asyncio.sleep(0.01)
    assert "アプリとウィンドウの操作" in app._gateway.can and "パソコンの操作" not in app._gateway.cannot
    app.say("メモ帳を開いて")
    await hears("メモ帳を開きました。")
    pc.opens("notepad", "メモ帳", "無題 - メモ帳")
    app.say("メモ帳を強制終了して")
    await hears("メモ帳を強制終了してもよろしいですか。保存していない内容は失われます。")
    app.say("いいえ")
    await hears("わかりました。やめておきます。")
    app.say("音量を上げて")
    await hears("音量を50%にしました。")
    app.say("元に戻して")
    await hears("元に戻しました。")
    assert pc.loud.percent == 40

    # What is allowed changes while it runs.
    app.allow(AllowConfig(apps="never"))
    app.say("音量を上げて")
    async with asyncio.timeout(10):
        while not any("しない設定" in getattr(event, "text", "") for event in happened):
            await asyncio.sleep(0.01)
    assert pc.loud.percent == 40
    app.let_into(PcConfig((str(work),)))
    assert app.computer.allowed.find("メモ.txt") == work / "メモ.txt"
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)


async def test_the_home(ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """From the settings to the lamp, by word, by tap and back again."""
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
    async with HomeAssistant().running() as ha:
        app = App(replace(load(), home=HomeConfig(ha.url, "リビング")), voice=False, screen=Silent)
        happened: list[Event] = []
        app._bus.subscribe(happened.append)

        def panel() -> Any:
            return app._door._board.everything().get("home")

        def said() -> list[str]:
            return [event.text for event in happened if isinstance(event, JarvisSaid)]

        async def until(true: Callable[[], object]) -> None:
            async with asyncio.timeout(10):
                while not true():
                    await asyncio.sleep(0.01)

        def lamp() -> Any:
            rooms = {room["name"]: room for room in panel()["rooms"]}
            return next(thing for thing in rooms["寝室"]["things"] if thing["id"] == "light.bed")

        running = asyncio.create_task(app.run())
        await until(lambda: panel() and panel()["status"] == "online")
        assert panel()["name"] == "うち"
        assert "家電の操作" in app._gateway.can and "予定の確認" not in app._gateway.can
        tomorrow = datetime.now().replace(hour=12, minute=0) + timedelta(days=1)
        app.plan([{"title": "映画", "begins": str(tomorrow), "ends": str(tomorrow), "whole_day": False}])
        assert "予定の確認" in app._gateway.can
        app.say("明日の予定は？")
        await until(lambda: "明日の予定は、12時から映画です。" in said())
        assert {"id": "scene.movie", "name": "映画モード", "action": "run_scene"} in panel()["scenes"]
        assert (lamp()["on"], lamp()["text"], lamp()["tap"]) == (False, "オフ", "on")

        app.say("寝室の電気をつけて")
        await until(lambda: "寝室の電気をつけました。" in said())
        await until(lambda: lamp()["on"])
        app.say("元に戻して")
        await until(lambda: "元に戻しました。" in said())
        await until(lambda: not lamp()["on"])
        app.touch("light.bed", "set_brightness", 40)
        await until(lambda: lamp()["text"] == "40%")

        # A door is not opened by one tap.
        app.touch("lock.entrance", "unlock")
        await until(lambda: any(isinstance(event, Problem) and "確認" in event.text for event in happened))
        assert ha.states["lock.entrance"]["state"] == "locked"
        app.touch("lock.entrance", "unlock", agreed=True)
        await until(lambda: ha.states["lock.entrance"]["state"] == "unlocked")
        await until(lambda: len(app._gateway.latest()) == 4)
        assert [entry.what for entry, _ in app._gateway.latest()] == [
            "玄関のスマートロックを開ける",
            "寝室のシーリングライトを明るさ40%にする",
            "元に戻す（寝室の電気をつける）",
            "寝室の電気をつける",
        ]
        # What the user forbids is no longer done, from one moment to the next.
        app.allow(AllowConfig(home="never"))
        app.say("寝室の電気を消して")
        await until(lambda: "それは、しない設定になっています。" in said())
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_what_is_told_is_known_after_a_new_start(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []

    def answer(request: dict[str, Any]) -> Any:
        if request["model"] == "big" and request["messages"]:
            seen.append(json.dumps(request["messages"], ensure_ascii=False))
        return chat(request)

    ollama.routes["POST /api/chat"] = answer
    ollama.routes["POST /api/embed"] = lambda request: {"embeddings": [[1.0] * 768 for _ in request["input"]]}
    lines = await converse(monkeypatch, capsys, cloud, "猫の名前はモモって覚えて", "17かける23は？")
    assert "JARVIS  猫の名前はモモ、と覚えました。" in lines
    lines = await converse(monkeypatch, capsys, cloud, "うちの猫の名前、何だっけ？", "覚えてることを教えて")
    assert "猫の名前はモモ" in seen[-1] and "17かける23は" in seen[-1]
    assert "JARVIS  覚えているのは、1件です。猫の名前はモモ。" in lines


async def test_nobody_waits_in_vain_after_a_crash(
    ollama: StubServer,
    home: Path,
    cloud: Cloud,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    file, at_work = home / "data" / "jarvis.db", list[str]()

    def answer(request: dict[str, Any]) -> Any:
        if request["model"] == "big" and request["messages"]:
            with closing(sqlite3.connect(file)) as there:
                at_work.extend(
                    row[0] for row in there.execute("SELECT value FROM marks WHERE name = 'at work'")
                )
        return chat(request)

    ollama.routes["POST /api/chat"] = answer
    lines = await converse(monkeypatch, capsys, cloud, "17かける23は？")
    assert at_work == ['["17かける23は？"]'.replace("？", "?")] and "JARVIS  391です。" in lines
    # This time it did not get so far.
    with closing(sqlite3.connect(file)) as there, there:
        there.execute("UPDATE marks SET value = ? WHERE name = 'at work'", (at_work[0],))
    lines = await converse(monkeypatch, capsys, cloud)
    told = "    [!] 「17かける23は?」の途中で止まってしまいました。もう一度頼んでください。".strip()
    assert any(told in line for line in lines)
    assert not any("途中で止まって" in line for line in await converse(monkeypatch, capsys, cloud))


async def test_a_command_that_fails_ends_nothing(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(self: App) -> str:
        raise RuntimeError("壊れています")

    monkeypatch.setattr(App, "usage", broken)
    lines = await converse(monkeypatch, capsys, cloud, "/usage", "おはよう")
    assert any("うまくいきませんでした: 壊れています" in line for line in lines)
    assert "JARVIS  おはようございます。" in lines


async def test_what_is_to_be_done_later(
    ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By the clock, and by what happens at home; on the screens, and after a new start."""
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
    monkeypatch.setattr("jarvis.routines.runner._SETTLES", 0)
    async with HomeAssistant().running() as ha:
        settings = replace(load(), home=HomeConfig(ha.url, "リビング"))
        app = App(settings, voice=False, screen=Silent)
        happened: list[Event] = []
        app._bus.subscribe(happened.append)

        def panel() -> Any:
            return app._door._board.everything()["later"]["rules"]

        def said() -> list[str]:
            return [event.text for event in happened if isinstance(event, JarvisSaid)]

        async def until(true: Callable[[], object]) -> None:
            async with asyncio.timeout(10):
                while not true():
                    await asyncio.sleep(0.01)

        running = asyncio.create_task(app.run())
        await until(lambda: app._home and app._home.link.status is Status.ONLINE)
        # It is not the home that answers to 「電気をつけて」 in there.
        app.say("玄関のドアが開いたら寝室の電気をつけて")
        await until(lambda: panel())
        assert ha.states["light.bed"]["state"] == "off"
        assert (panel()[0]["kind"], panel()[0]["what"]) == ("task", "寝室の電気をつける")
        assert (panel()[0]["when"], panel()[0]["due"]) == ("玄関のドアが開いたら", None)
        await ha.change("binary_sensor.door", "on")
        await until(lambda: ha.states["light.bed"]["state"] == "on")
        await until(lambda: "玄関のドアが開きました。寝室の電気をつけました。" in asides(happened))
        assert panel() == []

        app.say("1秒タイマー")
        await until(lambda: "1秒経ちました。" in said())
        assert app._door._board.everything()["rings"] == {
            "tone": "timer",
            "text": "1秒経ちました。",
            "later": 60,
        }
        app.put_off(60)
        await until(lambda: panel())
        assert panel()[0]["length"] == 60 and "1分後に、もう一度お知らせします。" in asides(happened)
        assert app._door._board.everything()["rings"]["tone"] == ""
        app.drop_rule(app.rules[0].id)
        await until(lambda: not app.rules)
        # Nothing rings any more, and nothing is being said.
        assert not app.quiet()

        assert (await app.plan_later("平日の7時に起こして")).startswith("平日の7時に")
        with pytest.raises(CannotDo, match="いつ何をするのか"):
            await app.plan_later("今日は寒いね")
        app.pause_rule(app.rules[0].id, True)
        assert (panel()[0]["when"], panel()[0]["active"]) == ("平日の7時", False)
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)

        again = App(settings, voice=False, screen=Silent)
        running = asyncio.create_task(again.run())
        await until(lambda: again._runner)
        assert [rule.active for rule in again.rules] == [False]
        again.pause_rule(again.rules[0].id, False)
        assert again.rules[0].due and again.rules[0].due > datetime.now()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_what_jarvis_says_by_itself(
    ollama: StubServer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The garage stands open, and then water runs out."""
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
    for wait in ("_SETTLES", "_CALM"):
        monkeypatch.setattr(f"jarvis.initiative.initiative.{wait}", 0)
    # Somebody is there, whether or not anybody has touched the computer on which this runs.
    monkeypatch.setattr(presence, "idle", lambda: 0.0)
    monkeypatch.setattr(presence, "stage", lambda: (presence.Stage.FREE, 0))
    monkeypatch.setattr(presence, "others_listen", lambda: False)
    async with HomeAssistant({**THINGS, **NOTICES}).running() as ha:
        app = App(replace(load(), home=HomeConfig(ha.url, "リビング")), voice=False, screen=Silent)
        happened: list[Event] = []
        app._bus.subscribe(happened.append)

        def said() -> list[str]:
            return [event.text for event in happened if isinstance(event, JarvisSaid)]

        async def until(true: Callable[[], object]) -> None:
            async with asyncio.timeout(10):
                while not true():
                    await asyncio.sleep(0.01)

        running = asyncio.create_task(app.run())
        await until(lambda: app._home and app._home.link.status is Status.ONLINE)
        # Whatever the time is where this runs
        noon = datetime(2027, 1, 6, 15, 20)
        app.initiative.now = lambda: noon
        app.say("状況報告")
        await until(lambda: any(text.startswith("特に問題はありません。") for text in said()))
        await ha.change("cover.garage", "open")
        await until(lambda: app._home and app._home.link.house.things["cover.garage"].state == "open")
        app.say("状況は？")
        await until(lambda: any(text.startswith("ガレージが開いています。") for text in said()))
        await until(lambda: "left open cover.garage" in app.initiative._since)
        noon += timedelta(minutes=10)
        app.initiative.stir()
        await until(lambda: "ガレージが、しばらく開いたままです。閉めましょうか。" in said())
        app.say("はい")
        await until(lambda: ha.states["cover.garage"]["state"] == "closing")

        # What is told can be chosen while it runs, but danger is told now.
        app.set_suggest(SuggestConfig(subjects=("danger",)))
        await ha.change("binary_sensor.leak", "on")
        leaks = "キッチンの水漏れセンサーが、水漏れを知らせています。"
        await until(lambda: app._door._board.everything()["rings"]["text"] == leaks)
        assert app.quiet()
        await until(lambda: not app._door._board.everything()["rings"]["tone"])
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


def asides(happened: list[Event]) -> list[str]:
    return [event.text for event in happened if isinstance(event, Aside)]
