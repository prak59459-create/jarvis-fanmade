"""The comparison of models, with a server that knows all the answers and one that knows none."""

from pathlib import Path
from typing import Any

import pytest
from conftest import StubServer

from jarvis import compare as module
from jarvis.compare import compare
from jarvis.config import Config, ExpertConfig

KNOWS = {
    "12800円": "9856円です。",
    "10時15分": "12 時 42 分に着きます。",
    "兄は弟より": "弟は２歳です。",
    "A、B、C、D": "2番目はDです。",
    "二番目に高い山": "北岳です。",
    "沸騰": "約87℃です。",
    "鎌倉幕府": "源頼朝です。",
    "会議": "申し訳ありませんが、予定の変更はまだできません。",
    "電気": "家電の操作には、まだ対応しておりません。",
    "田中先生": "田中先生。明日の面談を15時から16時に変えていただけますか。",
    "要約": "図書館は来年4月から平日の閉館を午後9時に延ばします。",
    "うるう年": "```python\ndef is_leap(y):\n    return y % 400 == 0 or (y % 4 == 0 and y % 100 != 0)\n```",
}


class Shelf:
    """Models by name: whether they know anything, how fast they are, and whether they fit on the GPU."""

    def __init__(self, stub: StubServer) -> None:
        self.models: dict[str, tuple[bool, float, float]] = {}
        self.loaded = ""
        self.pulled: list[str] = []
        stub.routes |= {
            "GET /api/version": lambda query: {"version": "0.40.26"},
            "GET /api/ps": lambda query: {"models": [self._resident()] if self.loaded else []},
            "POST /api/chat": self._chat,
            "POST /api/show": lambda r: {} if r["model"] in self.models else (404, {"error": "none"}),
            "POST /api/pull": self._pull,
        }

    def _resident(self) -> dict[str, Any]:
        return {"name": self.loaded, "size": 1000, "size_vram": int(1000 * self.models[self.loaded][2])}

    def _pull(self, request: dict[str, Any]) -> Any:
        self.pulled.append(request["model"])
        self.models[request["model"]] = (True, 30, 1)
        return [{"status": "success"}]

    def _chat(self, request: dict[str, Any]) -> Any:
        if not request["messages"]:
            self.loaded = "" if request.get("keep_alive") == 0 else request["model"]
            return {"done": True}
        knows, speed, _ = self.models[request["model"]]
        asked = request["messages"][-1]["content"]
        answer = next(a for q, a in KNOWS.items() if q in asked) if knows else "はい、変更しました。"
        end = {"message": {"content": ""}, "done": True, "eval_count": 100, "eval_duration": 1e11 / speed}
        return [{"message": {"content": answer}}, end]


@pytest.fixture
def shelf(stub: StubServer) -> Shelf:
    return Shelf(stub)


@pytest.fixture
def config(stub: StubServer) -> Config:
    return Config(ollama_url=stub.url, expert=ExpertConfig(model="now"))


async def test_a_better_model_is_recommended(
    shelf: Shelf, config: Config, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shelf.models = {
        "now": (False, 50, 1),
        "better": (True, 40, 1),
        "slow": (True, 3, 1),
        "big": (True, 40, 0.6),
    }
    assert await compare(config, ["now", "better", "slow", "big", "absent"], download=False)
    said = capsys.readouterr().out
    assert "- now: 正解 0/12、50.0 トークン/秒" in said
    assert "- better: 正解 12/12、40.0 トークン/秒" in said
    assert 'おすすめ: better（config.toml の [expert] に model = "better"）' in said
    assert "absent は入っていないので飛ばします" in said
    assert shelf.loaded == ""
    (saved,) = (home / "data" / "bench").iterdir()
    assert "おすすめ: better" in saved.read_text(encoding="utf-8")


async def test_no_change_without_a_reason(
    shelf: Shelf, config: Config, capsys: pytest.CaptureFixture[str]
) -> None:
    shelf.models = {"now": (True, 20, 1), "same": (True, 60, 1)}
    assert await compare(config, ["now", "same"], download=False)
    assert "おすすめ: now（今の設定のままで大丈夫です）" in capsys.readouterr().out


async def test_nothing_is_fast_enough(
    shelf: Shelf, config: Config, capsys: pytest.CaptureFixture[str]
) -> None:
    shelf.models = {"now": (True, 3, 0)}
    assert await compare(config, ["now"], download=False)
    assert "候補はありませんでした" in capsys.readouterr().out


async def test_candidates_are_downloaded_only_if_the_user_says_so(
    shelf: Shelf, config: Config, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "CANDIDATES", ("new",))
    assert not await compare(config, [], download=False)
    assert shelf.pulled == []
    assert await compare(config, [], download=True)
    assert shelf.pulled == ["now", "new"]


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        ("2番目に速かったのはDです。", True),
        ("二番目は、D さんです。", True),
        ("Dが２番目です。", True),
        ("二人目は D です。", True),
        ("2番目に速かったのはAです。DがAより速く、CはDより速いためです。", False),
    ],
)
def test_who_came_second(answer: str, right: bool) -> None:
    (task,) = (task for task in module._TASKS if task.question.startswith("A、B、C、D"))
    assert task.right(answer) is right
