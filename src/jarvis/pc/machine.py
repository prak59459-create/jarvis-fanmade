"""Tells how this computer is doing, what keeps it busy, and what has gone wrong with it."""

import asyncio
import platform
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.hands import CannotDo, Deed, Done, Tool
from ..core.text import fold
from ..system import Gauges, Load
from . import eventlog, state
from .kinds import how_big
from .state import Battery, Busy, Disk, Network, Program
from .words import Act, Order, read

_LISTED = 12


@dataclass(frozen=True)
class Snapshot:
    """How everything is at one moment."""

    load: Load
    disks: Sequence[Disk]
    battery: Battery | None
    # The busiest first
    programs: Sequence[Program]
    running_for: float
    worries: Sequence[str]


class Machine:
    """Looks after the computer itself. It changes nothing."""

    own = True
    can = ("パソコンの状態（CPU・GPU・メモリ・ディスク・ネットワーク）とエラーの確認",)
    cannot = ()

    def __init__(self, gauges: Gauges) -> None:
        self._gauges = gauges
        self._busy = Busy()

    def grasp(self, text: str) -> Deed | None:
        order = read(text)
        if order is None or order.act not in (Act.STATE, Act.BUSY):
            return None
        look = self._busiest if order.act is Act.BUSY else self._looks[order.what]

        async def do() -> Done:
            return Done(await asyncio.to_thread(look, order))

        return Deed("パソコンの状態を見る", do, looks=True)

    def concerns(self, text: str) -> bool:
        return bool(_ABOUT.search(fold(text)))

    def surroundings(self) -> str:
        return ""

    def snapshot(self) -> Snapshot:
        """For somebody who watches it."""
        load, disks, power = self._gauges.read(), state.disks(), state.battery()
        worries = tuple(state.worries(load, disks, power).values())
        return Snapshot(load, disks, power, self._busy.look(), state.running_for(), worries)

    def worries(self) -> dict[str, str]:
        """What is not as it should be, by what it is about."""
        return state.worries(self._gauges.read(), state.disks(), state.battery())

    def report(self) -> str:
        """All of it in a few lines."""
        load, disks, power = self._gauges.read(), state.disks(), state.battery()
        lines = [
            f"{platform.system()} {platform.release()}（{platform.version()}）、起動してから{how_long(state.running_for())}",
            f"CPU: {load.cpu:.0f}%",
            f"メモリ: {_gigabytes(load.memory)} / {_gigabytes(load.memory_total)} GB（{_percent(load)}%）",
        ]
        if gpu := load.gpu:
            memory = f"{_gigabytes(gpu.memory)} / {_gigabytes(gpu.memory_total)} GB"
            lines.append(f"GPU: {gpu.name}、{gpu.percent}%、{gpu.temperature}度、メモリ {memory}")
        lines += [
            f"ディスク {disk.name.rstrip(':')}: 空き {how_big(disk.free)} / {how_big(disk.total)}"
            for disk in disks
        ]
        if power:
            plugged = "電源につながっている" if power.plugged else "電源につながっていない"
            lines.append(f"バッテリー: {power.percent}%（{plugged}）")
        return "\n".join(
            [*lines, *(f"注意: {worry}" for worry in state.worries(load, disks, power).values())]
        )

    def network(self) -> str:
        """How it is connected, in a sentence or two. Takes a few seconds."""
        return _network(state.network())

    def busiest(self, *, by_memory: bool = False) -> str:
        """What keeps it busy, line by line."""
        lines = []
        for program in self._sorted(by_memory)[:_LISTED]:
            count = f"（{program.count}個）" if program.count > 1 else ""
            lines.append(f"- {program.name}: CPU {program.cpu:.0f}%、メモリ {how_big(program.memory)}{count}")
        return "\n".join(lines)

    def _sorted(self, by_memory: bool) -> list[Program]:
        programs = self._busy.look()
        return sorted(programs, key=lambda program: program.memory, reverse=True) if by_memory else programs

    # In a sentence

    @property
    def _looks(self) -> dict[str, Callable[[Order], str]]:
        return {
            "cpu": lambda _: f"CPUの使用率は{self._gauges.read().cpu:.0f}%です。",
            "gpu": lambda _: _gpu(self._gauges.read()),
            "memory": lambda _: _memory(self._gauges.read()),
            "disk": lambda order: _room(state.disks(), state.drive(order.which)),
            "battery": lambda _: _battery(),
            "network": lambda _: self.network(),
            "address": lambda _: f"このパソコンのIPアドレスは、{state.address()}です。",
            "uptime": lambda _: f"起動してから、{how_long(state.running_for())}たちました。",
            "all": lambda _: self._in_short(),
        }

    def _in_short(self) -> str:
        load, disks = self._gauges.read(), state.disks()
        told = [f"CPUは{load.cpu:.0f}%、メモリは{_percent(load)}%です。"]
        if load.gpu:
            told.append(f"GPUは{load.gpu.percent}%で、{load.gpu.temperature}度です。")
        if disks:
            told.append(_room(disks[:1]))
        worries = state.worries(load, disks, state.battery()).values()
        return "".join([*told, *(worries or ["特に問題はありません。"])])

    def _busiest(self, order: Order) -> str:
        by_memory = order.what == "memory"
        first = [
            f"{p.name}が{how_big(p.memory) if by_memory else f'{p.cpu:.0f}%'}"
            for p in self._sorted(by_memory)[:3]
        ]
        return f"いちばん{'メモリ' if by_memory else 'CPU'}を使っているのは、{'、'.join(first)}です。"

    # For the expert

    def tools(self) -> Sequence[Tool]:
        return (
            Tool(
                "pc_state",
                "パソコンの今の状態を見る。CPU、GPU、メモリ、ディスクの空き、バッテリー、起動してからの時間。"
                "重いときや、調子が悪いときは、まずこれを使う。",
                self._use_state,
            ),
            Tool(
                "busy_programs",
                "動いているアプリを、CPU かメモリを多く使っている順に見る。",
                self._use_busy,
                {"by": {"type": "string", "enum": ["cpu", "memory"]}},
            ),
            Tool(
                "network_state",
                "ネットワークの状態を見る。接続の種類、Wi-Fi の名前、アドレス、ルーターとインターネットの反応。",
                self._use_network,
            ),
            Tool(
                "read_errors",
                "Windows が記録したエラーを、最近のものから調べる。フリーズ、アプリの異常終了、ブルースクリーンの原因を探すときに使う。",
                self._use_errors,
                {"hours": {"type": "integer", "description": "何時間前から調べるか。書かなければ 48"}},
                # Every program can write into it whatever it likes.
                outside=True,
            ),
        )

    async def _use_state(self, _: Mapping[str, Any]) -> Deed:
        return _looks_at("パソコンの状態を見る", self.report)

    async def _use_busy(self, filled_in: Mapping[str, Any]) -> Deed:
        by_memory = filled_in.get("by") == "memory"
        return _looks_at("動いているアプリを見る", lambda: self.busiest(by_memory=by_memory))

    async def _use_network(self, _: Mapping[str, Any]) -> Deed:
        def look() -> str:
            now = state.network()
            lines = [
                f"- {c.adapter}（{'Wi-Fi' if c.wireless else '有線など'}）: ネットワーク「{c.network}」、"
                f"{'インターネットにつながっている' if c.online else 'インターネットにつながっていない'}、"
                f"リンク速度 {c.speed or '不明'}、アドレス {c.address or 'なし'}、ルーター {c.gateway or 'なし'}"
                for c in now.connections
            ] or ["- つながっているネットワークはない"]
            lines.append(f"ルーターの反応: {_answers(now.router)}")
            lines.append(f"インターネットの反応: {_answers(now.internet)}")
            lines.append(f"サイトの名前の解決（DNS）: {'できる' if now.names else 'できない'}")
            return "\n".join(lines)

        return _looks_at("ネットワークの状態を見る", look)

    async def _use_errors(self, filled_in: Mapping[str, Any]) -> Deed | str:
        try:
            hours = max(1, min(int(filled_in.get("hours") or 48), 24 * 30))
        except (TypeError, ValueError):
            return "hours には数字を書いてください。"

        def look() -> str:
            found = eventlog.troubles(hours)
            if not found:
                return f"この{hours}時間に、記録されたエラーはありません。"
            lines = [
                f"- {t.count}回、最後は{t.last:%m/%d %H:%M}: {t.source} {t.id}"
                f"{f'（{t.means}）' if t.means else ''} 「{t.said}」"
                for t in found[:_LISTED]
            ]
            return "\n".join([f"この{hours}時間のエラーは{len(found)}種類:", *lines])

        return _looks_at("エラーの記録を調べる", look)


# As it is after `fold`
_ABOUT = re.compile(
    r"cpu|gpu|めもり|ぐらぼ|vram|でぃすく|すとれーじ|空き容量|ばってりー|ねっとわーく|いんたーねっと|わいふぁい|wi-?fi|回線|(?<!おーぷん)るーたー|ipあどれす"
    r"|(?:ぱそこん|pc|あぷり|うぃんどうず|windows|げーむ|ねっと|画面).*(?:重|遅|おそ|熱|うるさ|固まっ|かたまっ|ふりーず|落ち|おかし|変|調子|不調|えらー|つなが|繋が|切れ|再起動し(?:た|ちゃ)|原因|止まっ)"
    r"|ぶるーすくりーん|くらっしゅ|強制終了し(?:た|ちゃ)|異常終了|動作が|えらー(?:ろぐ|を(?:調|見))|いべんと(?:ろぐ|びゅーあ)|(?:何|なに)が(?:重|めもり|cpu)"
    # 「なんか重いんだけど」, but neither 「重い話」 nor 「重いから持って」
    r"|^(?!.*(?:持|運|荷|話|気|体|頭|肩|胃))(?:なんか|なんだか|何か|ちょっと|すごく|めっちゃ|やけに|急に|最近|さっきから|、)*(?:重(?:い|たい|すぎる?|くなっ(?:た|て(?:い?る|きた)))|かくつく|かくかくする|もっさりする)"
    r"(?:ん(?:だ|です)|の(?:は|、|[?？]|$)|よ|ね|な|けど|から|か|、|。|[?？]|$)"
)


def _looks_at(what: str, look: Callable[[], str]) -> Deed:
    async def do() -> Done:
        return Done(await asyncio.to_thread(look))

    return Deed(what, do, looks=True)


def _gigabytes(mib: float) -> str:
    return f"{mib / 1024:.1f}"


def _percent(load: Load) -> int:
    return round(100 * load.memory / load.memory_total)


def _memory(load: Load) -> str:
    used, total = _gigabytes(load.memory), f"{load.memory_total / 1024:.0f}"
    return f"メモリは、{total}GBのうち{used}GB、{_percent(load)}%を使っています。"


def _gpu(load: Load) -> str:
    gpu = load.gpu
    if gpu is None:
        raise CannotDo("NVIDIA の GPU が見つかりません。")
    memory = f"メモリは{gpu.memory_total / 1024:.0f}GBのうち{_gigabytes(gpu.memory)}GBを使っています"
    return f"GPUの使用率は{gpu.percent}%、温度は{gpu.temperature}度で、{memory}。"


def _room(disks: Sequence[Disk], wanted: str = "") -> str:
    chosen = [disk for disk in disks if not wanted or disk.name.upper() == wanted]
    if not chosen:
        raise CannotDo(
            f"{wanted.rstrip(':')}ドライブはありません。" if wanted else "ディスクが見つかりません。"
        )
    each = [
        f"{disk.name.rstrip(':')}ドライブの空きは{disk.free / state.GIB:.0f}GBで、全体の{100 * disk.free / disk.total:.0f}%です。"
        for disk in chosen[:4]
    ]
    return "".join(each)


def _battery() -> str:
    now = state.battery()
    if now is None:
        raise CannotDo("このパソコンに、バッテリーはありません。")
    if now.plugged:
        return f"バッテリーは{now.percent}%で、電源につながっています。"
    left = f"あと{how_long(now.left)}ほど使えます。" if now.left else ""
    return f"バッテリーの残りは{now.percent}%です。{left}"


def _network(now: Network) -> str:
    out = next((c for c in now.connections if c.online), next(iter(now.connections), None))
    if out is None:
        return "ネットワークにつながっていません。"
    way = f"Wi-Fi「{out.network}」" if out.wireless else "有線"
    if now.internet is None:
        where = "ルーターは反応しています。" if now.router is not None else "ルーターも反応していません。"
        return f"{way}にはつながっていますが、インターネットに出られません。{where}"
    slow = "少し遅めです" if now.internet > 200 else "問題ありません"
    return f"{way}でインターネットにつながっています。反応は{now.internet:.0f}ミリ秒で、{slow}。"


def _answers(time: float | None) -> str:
    return "ない" if time is None else f"{max(time, 1):.0f} ミリ秒"


def how_long(seconds: float) -> str:
    """「3日と2時間」"""
    minutes = int(seconds // 60)
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days}日と{hours}時間"
    return f"{hours}時間{minutes}分" if hours else f"{minutes}分"
