"""How this computer is doing: its parts, its disks, its network, and what keeps it busy."""

import re
import socket
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass

import psutil

from ..core.hands import CannotDo
from ..system import Load
from . import windows

GIB = 1024**3
# Something on the internet that is always there, and that is not told anything but that somebody is here
_SOMEBODY = "www.google.com"
# From here on it is worth a word.
_FULL, _LITTLE_ROOM = 0.9, 15 * GIB
_HOT, _BUSY, _LOW = 85, 90, 15


@dataclass(frozen=True)
class Disk:
    # 「C:」
    name: str
    total: int
    free: int

    @property
    def is_full(self) -> bool:
        return self.free < self.total * (1 - _FULL) and self.free < _LITTLE_ROOM * 4


@dataclass(frozen=True)
class Battery:
    percent: int
    plugged: bool
    # How many seconds it will last
    left: int | None


@dataclass(frozen=True)
class Program:
    """All that runs under one name, together. In percent of the whole computer, and in bytes."""

    name: str
    cpu: float
    memory: int
    count: int


@dataclass(frozen=True)
class Connection:
    """One way out of the computer."""

    # 「Wi-Fi」, and the name of the network
    adapter: str
    network: str
    wireless: bool
    online: bool
    speed: str
    address: str
    gateway: str


@dataclass(frozen=True)
class Network:
    connections: Sequence[Connection]
    # How long it takes there and back, in milliseconds: to the router, and out to the internet. None: it does not
    # answer.
    router: float | None
    internet: float | None
    # Whether the names of web sites are found
    names: bool


def disks() -> list[Disk]:
    found: dict[str, Disk] = {}
    for part in psutil.disk_partitions():
        if "cdrom" in part.opts or not part.fstype or part.fstype == "squashfs":
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            # A card reader without a card
            continue
        found.setdefault(part.device, Disk(part.mountpoint.rstrip("\\") or "/", usage.total, usage.free))
    return list(found.values())


def battery() -> Battery | None:
    now = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if now is None:
        return None
    left = now.secsleft if isinstance(now.secsleft, int) and now.secsleft > 0 else None
    return Battery(round(now.percent), bool(now.power_plugged), left)


def running_for() -> float:
    """For how many seconds the computer has been on."""
    return time.time() - psutil.boot_time()


class Busy:
    """Which programs keep the computer busy, from one look to the next."""

    def __init__(self) -> None:
        self._last = float("-inf")

    def look(self) -> list[Program]:
        """The busiest first. The first look only starts the clock, so it waits a second for another one."""
        if time.monotonic() - self._last > 30:
            self._measure()
            time.sleep(1)
        return self._measure()

    def _measure(self) -> list[Program]:
        self._last = time.monotonic()
        cores = psutil.cpu_count() or 1
        found: dict[str, Program] = {}
        for process in psutil.process_iter():
            try:
                with process.oneshot():
                    name, cpu = process.name(), process.cpu_percent() / cores
                    memory, path = process.memory_info().rss, _path_of(process)
            except psutil.Error:
                continue
            if process.pid == 0:
                # What Windows calls idle is the opposite of busy.
                continue
            name = windows.called(path) or name.removesuffix(".exe")
            before = found.get(name, Program(name, 0, 0, 0))
            found[name] = Program(name, before.cpu + cpu, before.memory + memory, before.count + 1)
        return sorted(found.values(), key=lambda program: (round(program.cpu), program.memory), reverse=True)


def _path_of(process: psutil.Process) -> str:
    try:
        return process.exe()
    except psutil.Error:
        return ""


_CONNECTIONS = """
Get-NetConnectionProfile | ForEach-Object {
    $adapter = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue
    $where = @{ InterfaceIndex = $_.InterfaceIndex; AddressFamily = 'IPv4'; ErrorAction = 'SilentlyContinue' }
    $route = Get-NetRoute @where -DestinationPrefix '0.0.0.0/0' | Select-Object -First 1
    $address = Get-NetIPAddress @where | Select-Object -First 1
    [pscustomobject]@{
        adapter = $_.InterfaceAlias; network = $_.Name; online = "$($_.IPv4Connectivity) $($_.IPv6Connectivity)"
        medium = "$($adapter.PhysicalMediaType)"; speed = "$($adapter.LinkSpeed)"
        address = "$($address.IPAddress)"; gateway = "$($route.NextHop)"
    }
}
"""


def network() -> Network:
    """Takes a few seconds."""
    found = [
        Connection(
            str(row["adapter"]),
            str(row["network"]),
            "802.11" in str(row["medium"]),
            "Internet" in str(row["online"]),
            str(row["speed"]),
            str(row["address"]),
            str(row["gateway"]).replace("0.0.0.0", ""),
        )
        for row in windows.rows(_CONNECTIONS)
    ]
    router = next((_ping(connection.gateway) for connection in found if connection.gateway), None)
    return Network(found, router, *_way_out())


def address() -> str:
    """The one under which the others at home find this computer."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as line:
        try:
            # Nothing is sent. It only shows which way it would go.
            line.connect(("192.0.2.1", 9))
        except OSError as error:
            raise CannotDo("ネットワークにつながっていません。") from error
        return str(line.getsockname()[0])


def _way_out() -> tuple[float | None, bool]:
    try:
        places = socket.getaddrinfo(_SOMEBODY, 443, type=socket.SOCK_STREAM)
    except OSError:
        return None, False
    for family, kind, protocol, _, place in places[:3]:
        with socket.socket(family, kind, protocol) as line:
            line.settimeout(3)
            began = time.perf_counter()
            try:
                line.connect(place)
            except OSError:
                continue
            return (time.perf_counter() - began) * 1000, True
    return None, True


def _ping(where: str) -> float | None:
    try:
        done = subprocess.run(
            ["ping", "-n", "2", "-w", "1000", where],
            capture_output=True,
            timeout=6,
            creationflags=windows.HIDDEN,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    # 「時間 =1ms」 or 「時間 <1ms」, in whatever language and letters
    times = [float(found) for found in re.findall(rb"[=<]\s*(\d+)\s*ms", done.stdout)]
    return min(times) if times else None


def worries(load: Load, there: Sequence[Disk], power: Battery | None) -> dict[str, str]:
    """What is not as it should be, each in a sentence, by what it is about."""
    told = {
        f"disk {disk.name}": f"{disk.name.rstrip(':')} ドライブの空きが少なく、残りは{disk.free / GIB:.0f}GBです。"
        for disk in there
        if disk.is_full
    }
    if load.memory > load.memory_total * _FULL:
        used = 100 * load.memory // load.memory_total
        told["memory"] = f"メモリがほとんど空いていません（{used}%を使用中）。"
    if load.gpu and load.gpu.temperature >= _HOT:
        told["gpu"] = f"GPU の温度が{load.gpu.temperature}度と、高めです。"
    if load.cpu >= _BUSY:
        told["cpu"] = f"CPU がいっぱいに働いています（{load.cpu:.0f}%）。"
    if power and not power.plugged and power.percent <= _LOW:
        told["battery"] = f"バッテリーの残りが{power.percent}%です。"
    return told


def drive(said: str) -> str:
    """「cドライブの空き」 → 「C:」"""
    found = re.match(r"([a-z])どらいぶ|([a-z])ドライブ|([a-z]):", said.lower())
    return f"{next(letter for letter in found.groups() if letter).upper()}:" if found else ""
