"""How the computer is doing, and what is said about it. The numbers are made up."""

import sys
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import psutil
import pytest
from a_computer import do

from jarvis.core.hands import CannotDo, Deed
from jarvis.pc import eventlog, state, windows
from jarvis.pc.machine import Machine, how_long
from jarvis.pc.state import GIB, Battery, Busy, Connection, Disk, Network, Program
from jarvis.system import Gauges, GpuLoad, Load

LOAD = Load(12.4, 14 * 1024, 32 * 1024, GpuLoad("GeForce RTX 3060", 38, 8600, 12288, 52))
DISKS = [Disk("C:", 953 * GIB, 412 * GIB), Disk("D:", 1863 * GIB, 1207 * GIB)]
WIFI = Connection("Wi-Fi", "home", True, True, "866 Mbps", "192.168.0.5", "192.168.0.1")


class Now:
    """What the computer would say."""

    load = LOAD
    disks = DISKS
    battery: Battery | None = None
    network = Network([WIFI], 2.0, 14.0, True)
    programs = (Program("Google Chrome", 9, 3 * GIB, 31), Program("Ollama", 2, 5 * GIB, 1))

    def read(self) -> Load:
        return self.load


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Now:
    now = Now()
    monkeypatch.setattr(state, "disks", lambda: now.disks)
    monkeypatch.setattr(state, "battery", lambda: now.battery)
    monkeypatch.setattr(state, "network", lambda: now.network)
    monkeypatch.setattr(state, "running_for", lambda: 19_230.0)
    monkeypatch.setattr(state, "address", lambda: "192.168.0.5")
    monkeypatch.setattr(Busy, "look", lambda self: list(now.programs))
    return now


@pytest.fixture
def machine(now: Now) -> Machine:
    gauges: Any = now
    return Machine(gauges)


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("CPUの使用率は？", "CPUの使用率は12%です。"),
        (
            "GPUの温度は？",
            "GPUの使用率は38%、温度は52度で、メモリは12GBのうち8.4GBを使っています。",
        ),
        ("メモリの使用量は？", "メモリは、32GBのうち14.0GB、44%を使っています。"),
        ("Dドライブの空きは？", "Dドライブの空きは1207GBで、全体の65%です。"),
        (
            "空き容量は？",
            "Cドライブの空きは412GBで、全体の43%です。Dドライブの空きは1207GBで、全体の65%です。",
        ),
        ("IPアドレスは？", "このパソコンのIPアドレスは、192.168.0.5です。"),
        ("パソコンの起動時間は？", "起動してから、5時間20分たちました。"),
        (
            "ネットにつながってる？",
            "Wi-Fi「home」でインターネットにつながっています。反応は14ミリ秒で、問題ありません。",
        ),
        (
            "パソコンの調子はどう？",
            "CPUは12%、メモリは44%です。GPUは38%で、52度です。"
            "Cドライブの空きは412GBで、全体の43%です。特に問題はありません。",
        ),
        ("何が重いの？", "いちばんCPUを使っているのは、Google Chromeが9%、Ollamaが2%です。"),
        (
            "一番メモリを使ってるアプリは？",
            "いちばんメモリを使っているのは、Ollamaが5.0 GB、Google Chromeが3.0 GBです。",
        ),
    ],
)
async def test_the_answer_comes_at_once(machine: Machine, asked: str, said: str) -> None:
    deed = machine.grasp(asked)
    assert deed and deed.looks
    assert (await do(deed)).said == said


async def test_what_is_not_there(machine: Machine, now: Now) -> None:
    now.load = Load(1, 1, 100, None)
    for asked, why in {
        "GPUの温度は？": "GPU が見つかりません",
        "Zドライブの空きは？": "Zドライブはありません",
        "バッテリーの残量は？": "バッテリーはありません",
    }.items():
        with pytest.raises(CannotDo, match=why):
            await do(machine.grasp(asked))


async def test_a_battery(machine: Machine, now: Now) -> None:
    now.battery = Battery(80, True, None)
    deed = machine.grasp("バッテリーの残量は？")
    assert (await do(deed)).said == "バッテリーは80%で、電源につながっています。"
    now.battery = Battery(12, False, 1500)
    assert (await do(deed)).said == "バッテリーの残りは12%です。あと25分ほど使えます。"
    assert "バッテリーの残りが12%です。" in machine.snapshot().worries


@pytest.mark.parametrize(
    ("network", "said"),
    [
        (Network([], None, None, False), "ネットワークにつながっていません。"),
        (
            Network([WIFI], 2.0, None, False),
            "Wi-Fi「home」にはつながっていますが、インターネットに出られません。ルーターは反応しています。",
        ),
        (
            Network([Connection("イーサネット", "home", False, False, "", "", "")], None, None, False),
            "有線にはつながっていますが、インターネットに出られません。ルーターも反応していません。",
        ),
        (
            Network([WIFI], 2.0, 350.0, True),
            "Wi-Fi「home」でインターネットにつながっています。反応は350ミリ秒で、少し遅めです。",
        ),
    ],
)
def test_the_network(machine: Machine, now: Now, network: Network, said: str) -> None:
    now.network = network
    assert machine.network() == said


def test_what_is_not_as_it_should_be() -> None:
    hot = Load(97, 31 * 1024, 32 * 1024, GpuLoad("GPU", 99, 1, 2, 91))
    disks = [Disk("C:", 500 * GIB, 20 * GIB), Disk("D:", 4000 * GIB, 300 * GIB)]
    told = list(state.worries(hot, disks, None).values())
    assert told == [
        "C ドライブの空きが少なく、残りは20GBです。",
        "メモリがほとんど空いていません（96%を使用中）。",
        "GPU の温度が91度と、高めです。",
        "CPU がいっぱいに働いています（97%）。",
    ]
    assert not state.worries(LOAD, DISKS, Battery(10, True, None))


def test_for_whoever_watches_it(machine: Machine) -> None:
    now = machine.snapshot()
    assert (now.load, now.disks, now.running_for) == (LOAD, DISKS, 19_230.0)
    assert [program.name for program in now.programs] == ["Google Chrome", "Ollama"]
    report = machine.report()
    assert "CPU: 12%" in report and "ディスク C: 空き 412 GB / 953 GB" in report
    assert "GPU: GeForce RTX 3060、38%、52度、メモリ 8.4 / 12.0 GB" in report


async def test_for_the_expert(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = {tool.name: tool for tool in machine.tools()}

    async def told(name: str, **filled_in: object) -> str:
        return (await do(await tools[name].use(filled_in))).said

    assert (await told("busy_programs", by="memory")).splitlines() == [
        "- Ollama: CPU 2%、メモリ 5.0 GB",
        "- Google Chrome: CPU 9%、メモリ 3.0 GB（31個）",
    ]
    network = await told("network_state")
    assert "リンク速度 866 Mbps" in network and "ルーターの反応: 2 ミリ秒" in network
    assert tools["read_errors"].outside
    monkeypatch.setattr(eventlog, "troubles", lambda hours: [])
    assert await told("read_errors") == "この48時間に、記録されたエラーはありません。"
    assert not isinstance(await tools["read_errors"].use({"hours": "many"}), Deed)


async def test_errors_are_put_together_and_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    def row(source: str, id: int, at: str, said: str = "") -> dict[str, object]:
        return {"source": source, "id": id, "at": at, "said": said}

    asked: list[str] = []

    def rows(script: str, limit: float) -> list[dict[str, object]]:
        asked.append(script)
        return [
            row("Application Error", 1000, "2026-12-30T21:00:00", "障害が発生しているアプリ:\r\n  game.exe"),
            row("Microsoft-Windows-Kernel-Power", 41, "2026-12-30T20:00:00"),
            row("Application Error", 1000, "2026-12-29T21:00:00", "older"),
            row("Something", 7, "2026-12-28T00:00:00", "x" * 900),
        ]

    monkeypatch.setattr(windows, "rows", rows)
    first, second, third = eventlog.troubles(24)
    assert (first.source, first.count, first.last) == ("Application Error", 2, datetime(2026, 12, 30, 21))
    assert first.said == "障害が発生しているアプリ: game.exe" and "異常終了" in first.means
    assert second.source == "Kernel-Power" and "停電" in second.means
    assert third.means == "" and len(third.said) == 300
    assert "Level = 1, 2" in asked[0]


# What the computer itself says, on whichever these tests run


def test_the_computer_itself() -> None:
    assert (disks := state.disks()) and all(0 <= disk.free <= disk.total for disk in disks)
    assert state.running_for() > 0
    power = state.battery()
    assert power is None or 0 <= power.percent <= 100
    assert 0 <= Gauges().read().cpu <= 100
    mine = [program for program in Busy()._measure() if program.memory]
    assert mine and all(program.count > 0 and program.cpu >= 0 for program in mine)


def test_a_drive_without_a_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    parts = [
        SimpleNamespace(device="C:\\", mountpoint="C:\\", fstype="NTFS", opts="rw,fixed"),
        SimpleNamespace(device="D:\\", mountpoint="D:\\", fstype="", opts="removable"),
        SimpleNamespace(device="E:\\", mountpoint="E:\\", fstype="UDF", opts="ro,cdrom"),
        SimpleNamespace(device="F:\\", mountpoint="F:\\", fstype="FAT32", opts="rw,removable"),
    ]

    def usage(where: str) -> object:
        if where == "F:\\":
            raise PermissionError("not ready")
        return SimpleNamespace(total=100, free=60)

    monkeypatch.setattr(psutil, "disk_partitions", lambda: parts)
    monkeypatch.setattr(psutil, "disk_usage", usage)
    assert state.disks() == [Disk("C:", 100, 60)]


@pytest.mark.parametrize(
    ("seconds", "said"), [(59, "0分"), (3_660, "1時間1分"), (90_000, "1日と1時間"), (300_000, "3日と11時間")]
)
def test_how_long(seconds: float, said: str) -> None:
    assert how_long(seconds) == said


@pytest.mark.parametrize(("said", "drive"), [("cドライブの空き", "C:"), ("e:", "E:"), ("空き容量", "")])
def test_which_drive(said: str, drive: str) -> None:
    assert state.drive(said) == drive


@pytest.mark.parametrize(
    ("text", "about_it"),
    [
        ("最近パソコンが重いんだけど、原因を調べて", True),
        ("ブルースクリーンになった理由は？", True),
        ("GPUの温度が高い気がする", True),
        ("ゲームがよく落ちるのはなぜ？", True),
        ("なんか重いんだけど", True),
        ("重い", True),
        ("さっきからカクカクする", True),
        ("最近重くなってきた", True),
        ("重い話だね", False),
        ("重いから持って", False),
        ("荷物が重いんだけど", False),
        ("オープンルーターに聞いて", False),
        ("気分が重い", False),
        ("新しいパソコンのおすすめは？", False),
    ],
)
def test_when_the_expert_gets_these_tools(machine: Machine, text: str, about_it: bool) -> None:
    assert machine.concerns(text) is about_it


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can say it")
def test_elsewhere_the_network_can_not_be_told() -> None:
    with pytest.raises(CannotDo):
        state.network()
