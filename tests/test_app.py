"""The program as a whole, started the way the user starts it, with stand-ins for Ollama and VOICEVOX."""

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import Cloud, StubServer, events

from jarvis import system, team
from jarvis.app import App
from jarvis.config import Config, load
from jarvis.core.cloud import GROQ, Provider

END = {"message": {"content": ""}, "done": True}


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
    asked = lines.index("        … Groq で調べています")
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


async def test_the_user_is_told_when_the_gpu_is_full(
    ollama: StubServer, cloud: Cloud, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resident = {"name": "big", "size": 100, "size_vram": 60}
    ollama.routes["GET /api/ps"] = lambda query: {"models": [resident]}
    monkeypatch.setattr(system, "gpu", lambda: system.Gpu("GPU", "1", 8000, 7900))
    lines = await converse(monkeypatch, capsys, cloud, "おはよう", "17かける23は？")
    assert sum("GPU のメモリが足りず" in line for line in lines) == 1
