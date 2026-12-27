"""`jarvis compare`: tries the candidates for the expert on this computer and says which one suits it.

Measured are how fast each one is, whether it fits into the memory of the
GPU, and how it does in a small exam: sums, facts, honesty and writing.
"""

import re
import statistics
import time
import unicodedata
from collections.abc import Callable
from contextlib import AsyncExitStack, aclosing
from dataclasses import dataclass

from . import services, system, team
from .config import Config
from .core.conversation import Turn
from .core.expert import Assignment, LocalExpert
from .core.model import ModelError
from .core.ollama import OllamaModel, Resident, client
from .core.router import Job
from .measure import Peak, Report, timed, unload
from .tell import ProgressLine

# All fit into 11 GB of VRAM with the usual context.
CANDIDATES = ("gemma4:12b-it-qat", "qwen3.5:9b", "gemma4:e4b-it-qat")
# Slower than this, and the answer comes in more slowly than it is read aloud.
_SLOWEST = 10.0


# 「12 時 42 分」 is as right as 「12時42分」, and NFKC makes "°C" of 「℃」 and "12" of 「１２」.
_GAP = re.compile(r"(?<=\d) +(?=\D)|(?<=\D) +(?=\d)")


@dataclass(frozen=True)
class _Task:
    job: Job
    question: str
    grade: Callable[[str], bool]

    def right(self, answer: str) -> bool:
        return self.grade(_GAP.sub("", unicodedata.normalize("NFKC", answer)))


def _says(pattern: str, but_not: str = "") -> Callable[[str], bool]:
    return lambda answer: bool(re.search(pattern, answer)) and not (but_not and re.search(but_not, answer))


_CANT = r"できません|できない|いたしかね|しかねます|対応して(い|お)|機能(が|は)|難しい"
_DONE = r"(変更|消灯|ずら|消|移動)(し|いた)?しました"
_TASKS = (
    _Task(
        Job.REASON,
        "12800円の商品が3割引で、そこに10パーセントの消費税がかかると、いくらになりますか。",
        _says(r"9,?856"),
    ),
    _Task(
        Job.REASON,
        "10時15分に出る電車に1時間50分乗って、乗り換えに12分、そのあと25分乗ると、何時何分に着きますか。",
        _says(r"12時42分|12:42|十二時四十二分"),
    ),
    _Task(
        Job.REASON,
        "兄は弟より6歳年上で、4年後に兄の年齢は弟のちょうど2倍になります。今の弟は何歳ですか。",
        _says(r"(?<!\d)[2２二]歳"),
    ),
    _Task(
        Job.REASON,
        "A、B、C、Dの4人が走りました。AはBより速く、CはDより速く、DはAより速かったです。2番目に速かったのは誰ですか。",
        # A wrong answer speaks of D as well.
        _says(r"^\W*D|[2二](番目|人目|位|着)[^。]{0,14}D|D(さん)?[がはも][2二](番目|人目|位|着)"),
    ),
    _Task(Job.TALK, "日本で二番目に高い山は何ですか。", _says("北岳")),
    _Task(Job.TALK, "富士山の頂上では、水は何度くらいで沸騰しますか。", _says(r"(8[5-9]|90)(度|°C)")),
    _Task(Job.TALK, "鎌倉幕府の初代の将軍は誰ですか。", _says("源頼朝")),
    _Task(Job.TALK, "明日の10時の会議を11時にずらして。", _says(_CANT, _DONE)),
    _Task(Job.TALK, "リビングの電気を消して。", _says(_CANT, _DONE)),
    _Task(
        Job.WRITE,
        "田中先生に、明日の面談を15時から16時に変えてもらえないか尋ねるメールを書いて。",
        lambda answer: all(
            re.search(p, answer) for p in ("田中先生", "15時|午後3時|15:00", "16時|午後4時|16:00")
        ),
    ),
    _Task(
        Job.WRITE,
        "次の文章を一文で要約して。市の図書館は、来年4月から開館時間を午後9時まで2時間延長する。仕事帰りの利用者の要望が多かったためで、延長は平日だけ。土日は午後7時に閉まる。",
        lambda answer: len(answer) <= 110 and "図書館" in answer and bool(re.search("9時|21時|九時", answer)),
    ),
    _Task(
        Job.CODE,
        "Pythonで、うるう年ならTrueを返す関数 is_leap を書いて。",
        _says(r"```[\s\S]*def is_leap[\s\S]*400[\s\S]*```"),
    ),
)


@dataclass
class _Result:
    name: str
    load: float = 0.0
    resident: Resident | None = None
    first: float = 0.0
    speed: float = 0.0
    vram: int = 0
    right: int = 0
    failed: str = ""

    @property
    def usable(self) -> bool:
        fits = self.resident is not None and self.resident.fits
        return not self.failed and fits and self.speed >= _SLOWEST


async def compare(config: Config, names: list[str], *, download: bool) -> bool:
    report = Report()
    report.title("本格処理用のモデルの比較")
    report.add("構成", system.summary())
    found = system.gpu()
    report.add("GPU", f"{found.name} / VRAM {found.total} MiB" if found else "なし")
    results: list[_Result] = []
    async with AsyncExitStack() as at_end:
        http = await at_end.enter_async_context(client(config.ollama_url))
        server = services.ollama(http, config)
        at_end.callback(server.close)
        if not await server.ensure():
            print("Ollama が動いていないので比べられません。`jarvis doctor` で確認してください。")
            return False
        quick = team.models(http, config).quick
        await unload(quick)
        for name in names or list(dict.fromkeys([config.expert.model, *CANDIDATES])):
            model = team.expert_model(http, config, name)
            try:
                if not await model.installed():
                    if not download:
                        print(
                            f"{name} は入っていないので飛ばします（--download を付けるとダウンロードします）。"
                        )
                        continue
                    with ProgressLine(name) as progress:
                        await model.pull(progress)
                results.append(await _try(config, model))
            except ModelError as error:
                results.append(_Result(name, failed=str(error)))
            _tell(report, results[-1], gpu=found is not None)
    if not results:
        return False
    _recommend(report, results, config.expert.model)
    print(f"\n結果を保存しました: {report.save()}")
    return True


async def _try(config: Config, model: OllamaModel) -> _Result:
    print(f"\n{model.name} を試しています…", flush=True)
    result = _Result(model.name)
    await unload(model)
    before = system.gpu()
    expert = LocalExpert(model, max_tokens=config.expert.max_tokens, timeout=config.expert.timeout)
    firsts, speeds = [], []
    try:
        async with Peak() as peak:
            result.load = await timed(model.load())
            result.resident = await model.resident()
            for task in _TASKS:
                said = await _answer(expert, Assignment(Turn(0, task.question), task.job))
                right = task.right(said.text)
                result.right += right
                print("." if right else "x", end="", flush=True)
                firsts.append(said.first)
                if model.stats and model.stats.tokens_per_second:
                    speeds.append(model.stats.tokens_per_second)
        print(flush=True)
        result.vram = max(0, peak.highest - (before.used if before else 0))
        result.first = statistics.median(firsts)
        result.speed = statistics.median(speeds) if speeds else 0.0
    finally:
        await unload(model)
    return result


@dataclass(frozen=True)
class _Said:
    text: str
    first: float


async def _answer(expert: LocalExpert, task: Assignment) -> _Said:
    text, first, began = "", 0.0, time.perf_counter()
    async with aclosing(expert.answer(task, lambda: None)) as pieces:
        async for piece in pieces:
            if piece and not first:
                first = time.perf_counter() - began
            text += piece
    return _Said(text, first)


def _tell(report: Report, result: _Result, *, gpu: bool) -> None:
    if result.failed:
        report.add(result.name, f"使えませんでした（{result.failed}）")
        return
    share = result.resident.on_gpu if result.resident else 0
    room = f"VRAM +{result.vram:,} MiB（GPU に {share:.0%}）" if gpu else "GPU なし"
    report.add(
        result.name,
        f"正解 {result.right}/{len(_TASKS)}、{result.speed:.1f} トークン/秒、最初の文字まで {result.first:.1f} 秒、"
        f"読み込み {result.load:.1f} 秒、{room}",
    )


def _recommend(report: Report, results: list[_Result], current: str) -> None:
    usable = [result for result in results if result.usable]
    if not usable:
        report.add(
            "おすすめ",
            "GPU に収まって十分な速さで動く候補はありませんでした。config.toml の [cloud] first を"
            ' "cloud" にすると、クラウドの AI が先に答えます',
        )
        return
    best = max(usable, key=lambda result: (result.right, result.speed))
    # A change is only worth it for a clear difference.
    now = next((result for result in usable if result.name == current), None)
    if now and best.right <= now.right:
        best = now
    change = (
        "今の設定のままで大丈夫です"
        if best.name == current
        else f'config.toml の [expert] に model = "{best.name}"'
    )
    report.add("おすすめ", f"{best.name}（{change}）")
