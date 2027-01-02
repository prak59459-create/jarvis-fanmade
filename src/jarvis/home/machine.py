"""Home Assistant on this PC, in a virtual machine of its own, the way its makers recommend it for Windows.

VirtualBox runs the machine, and Home Assistant OS is all that is in it. From
then on it looks after itself: updates are offered on its own page. JARVIS only
starts the machine when it starts itself, and leaves it running.
"""

import asyncio
import contextlib
import locale
import logging
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import psutil

from .. import downloads
from ..downloads import Download, DownloadFailed
from ..ipad import pairing
from ..tell import Teller
from .sign_in import PORT, is_there

log = logging.getLogger(__name__)

NAME = "JARVIS Home Assistant"
IMAGE = Download(
    "https://os-artifacts.home-assistant.io/18.4/haos_ova-18.4.vdi.zip",
    560_370_635,
    "e46c3b9bcf437ff56e5905b29e92ebaef4a50dac376eb8d919c29fbcea33b7be",
)
# As the makers of Home Assistant recommend
_MEMORY, _CPUS = 2048, 2
_DISK = 32 * 1024
_DISK_NAME = "home-assistant.vdi"
# While it is made: the image, and the same unpacked.
_ROOM = 8e9
_MOST_MEMORY_LEFT = 3e9

_VIRTUALBOX = "https://www.virtualbox.org/wiki/Downloads"
# In the home network it goes by its own name. Behind the PC only the PC gets at it, and there the usual port of
# web pages may be taken.
_OPEN, _BEHIND = "http://homeassistant.local", f"http://127.0.0.1:{PORT}"
_WAY_IN = f"jarvis,tcp,127.0.0.1,{PORT},,80"
# The machine is up long before Home Assistant is, and says that it is getting ready.
_FIRST_SIGN = 300.0
_FIRST_START = 2400.0
_LIMIT = 120.0
_INSTALL_LIMIT = 1200.0
# VirtualBox itself may fail, and that more than once.
_TRIES = 3
# So often it is looked whether it has died. It takes ever longer if that happens again and again.
_LOOKS, _LOOKS_RARELY = 60.0, 3600.0
# How long it may say nothing at all before it gets a new network, and how long a word may take.
_MUTE, _A_WORD = 180.0, 8.0


class NotBuilt(Exception):
    """There is no machine; the message says why, for the user."""


def manager() -> str | None:
    """The program that looks after the virtual machines, if VirtualBox is there."""
    if sys.platform != "win32":
        return shutil.which("VBoxManage")
    places = [os.environ.get("VBOX_MSI_INSTALL_PATH"), _registered()]
    places += [
        str(Path(os.environ[name]) / "Oracle" / "VirtualBox")
        for name in ("ProgramW6432", "ProgramFiles")
        if name in os.environ
    ]
    files = [Path(place) / "VBoxManage.exe" for place in places if place]
    return next((str(file) for file in files if file.is_file()), None)


def trouble(folder: Path) -> str:
    """What speaks against having it on this PC; empty if nothing does."""
    if sys.platform != "win32":
        return "自動で作れるのは Windows だけです。"
    if psutil.virtual_memory().total < _MOST_MEMORY_LEFT + _MEMORY * 2**20:
        return "メモリが足りません。Home Assistant だけで 2 GB 使います。"
    there = next((p for p in (folder, *folder.parents) if p.is_dir()), None)
    if there and shutil.disk_usage(there).free < _ROOM:
        return f"ディスクの空きが足りません。{_ROOM / 1e9:.0f} GB 要ります。"
    return ""


async def is_built() -> bool:
    return bool(manager()) and f'"{NAME}"' in await _manage("list", "vms")


async def is_running() -> bool:
    return bool(manager()) and f'"{NAME}"' in await _manage("list", "runningvms")


async def start(folder: Path, url: str = "") -> None:
    """Starts the machine, unless it runs already.

    If its folder was moved, VirtualBox has lost it. Then it is made again, around the disk on which everything is
    that Home Assistant knows, and in a way that it can still be reached at `url`.
    """
    if not manager():
        raise NotBuilt("VirtualBox がありません。")
    if await is_running():
        return
    disk = folder / _DISK_NAME
    if disk.exists():
        for id, file in _entries():
            if not file.exists():
                # VirtualBox would go on listing it, and may even take it for the one that there is.
                with contextlib.suppress(NotBuilt):
                    await _manage("unregistervm", id)
    if not await is_built():
        if not disk.exists():
            raise NotBuilt(
                "仮想のパソコンがありません。「家電をつなぐ…」の「このパソコンに作る…」で作れます。"
            )
        log.warning("VirtualBox has lost the machine; it is made again around its disk")
        await _make(folder, disk, "" if url == _BEHIND else await _adapter())
    elif url == _BEHIND and not await _is_behind():
        # What is changed while it runs may be forgotten if it dies.
        with contextlib.suppress(NotBuilt):
            await _manage("modifyvm", NAME, "--natpf1", "delete", _WAY_IN.partition(",")[0])
        await _manage("modifyvm", NAME, *_network(""))
    try:
        await _manage("startvm", NAME, "--type", "headless")
    except NotBuilt as error:
        raise NotBuilt(_why_not_started(str(error))) from error


async def keep_up(folder: Path, url: str, missed: Callable[[], bool]) -> None:
    """Starts the machine, and again whenever it has died. One that somebody has switched off stays off.

    `missed`: whether nobody gets through to Home Assistant. Otherwise there is nothing to look after.
    """
    await start(folder, url)
    pause, silence = _LOOKS, _Silence(url)
    while True:
        await asyncio.sleep(pause)
        if not missed():
            pause, silence = _LOOKS, _Silence(url)
            continue
        try:
            if await _has_died():
                log.warning("the machine has died; it is started again")
                pause = min(2 * pause, _LOOKS_RARELY)
                await start(folder, url)
            elif await is_running() and await silence.is_too_long():
                pause = min(2 * pause, _LOOKS_RARELY)
                await _wake(folder, url)
        except NotBuilt as error:
            log.warning("the machine does not come back: %s", error)


class _Silence:
    """How long nothing at all has come from a machine that runs, not even that nobody is there.

    That happens behind this PC, when the network that VirtualBox plays for it hangs.
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._heard = self._now()

    async def is_too_long(self) -> bool:
        if self._url != _BEHIND or await _says_something(self._url):
            self._heard = self._now()
        elif self._now() - self._heard > _MUTE:
            self._heard = self._now()
            return True
        return False

    def _now(self) -> float:
        return asyncio.get_running_loop().time()


async def _says_something(url: str) -> bool:
    """Whether the machine does anything when somebody knocks, even if it only shuts the door."""
    parts = urlsplit(url)
    try:
        async with asyncio.timeout(_A_WORD):
            reader, writer = await asyncio.open_connection(parts.hostname, parts.port or 80)
            with contextlib.closing(writer), contextlib.suppress(ConnectionError):
                writer.write(b"GET / HTTP/1.0\r\n\r\n")
                await reader.read(1)
        return True
    except (OSError, TimeoutError):
        return False


async def _wake(folder: Path, url: str) -> None:
    """Gives the machine a new network. It sleeps for that, and then goes on where it was."""
    log.warning("nothing comes from the machine any more; it goes on with a new network")
    try:
        await _manage("controlvm", NAME, "savestate")
    except NotBuilt as error:
        log.warning("it does not go to sleep: %s", error)
        await _manage("controlvm", NAME, "poweroff")
    await start(folder, url)


async def _has_died() -> bool:
    """Whether it has ended, but was not switched off."""
    return bool(
        re.search(r'^VMState="aborted', await _manage("showvminfo", NAME, "--machinereadable"), re.MULTILINE)
    )


async def stop(patience: float = 90.0) -> None:
    """Has Home Assistant close down in good order, as if somebody had pressed the button of the computer."""
    if not await is_running():
        return
    await _manage("controlvm", NAME, "acpipowerbutton")
    try:
        async with asyncio.timeout(patience):
            while await is_running():
                await asyncio.sleep(1)
    except TimeoutError:
        await _manage("controlvm", NAME, "savestate")


async def build(folder: Path, tell: Teller, *, first_sign: float = _FIRST_SIGN) -> str:
    """Makes the machine and starts it; returns the address of Home Assistant once that answers."""
    tell.step(1, 4, "VirtualBox（仮想のパソコンを動かすプログラム）")
    await _virtualbox(tell)
    if await is_built():
        tell.step(2, 4, "仮想のパソコン")
        tell.say("  もうあります。")
    else:
        tell.step(2, 4, "Home Assistant")
        disk = await _image(folder, tell)
        tell.step(3, 4, "仮想のパソコン")
        await _make(folder, disk, await _adapter())
        tell.say(f"  作りました: メモリ {_MEMORY // 1024} GB、ディスク 最大 {_DISK // 1024} GB")
    tell.step(4, 4, "はじめての起動")
    await start(folder)
    return await _wait(folder, tell, first_sign)


# The parts of the work


async def _virtualbox(tell: Teller) -> None:
    if there := manager():
        tell.say(f"  入っています: {Path(there).parent}")
        return
    winget = shutil.which("winget")
    if not winget:
        raise NotBuilt(f"VirtualBox を {_VIRTUALBOX} から入れて、もう一度始めてください。")
    tell.say("  入れています。数分かかります。Windows の確認が出たら、「はい」を選んでください。")
    said = ""
    try:
        said = await _run(
            *(winget, "install", "--exact", "--id", "Oracle.VirtualBox", "--source", "winget", "--silent"),
            *("--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"),
            limit=_INSTALL_LIMIT,
        )
    except NotBuilt as error:
        said = str(error)
    if not manager():
        log.warning("VirtualBox was not installed: %s", said)
        last = said.strip().splitlines()[-1:] or ["?"]
        raise NotBuilt(
            f"VirtualBox を入れられませんでした（{last[0].strip()}）。"
            f"{_VIRTUALBOX} から入れて、もう一度始めてください。"
        )
    tell.say("  入れました。")


async def _image(folder: Path, tell: Teller) -> Path:
    """Home Assistant OS, as the disk of a virtual machine."""
    disk = folder / _DISK_NAME
    if not disk.exists():
        with tell.progress("Home Assistant OS") as progress:
            try:
                await downloads.fetch(IMAGE, folder, progress)
            except DownloadFailed as error:
                raise NotBuilt(str(error)) from error
        tell.say("  展開しています…")
        await asyncio.to_thread(_unpack, folder / IMAGE.name, disk)
    return disk


def _unpack(archive: Path, disk: Path) -> None:
    unfinished = disk.with_suffix(".part")
    with zipfile.ZipFile(archive) as content:
        (inside,) = (name for name in content.namelist() if name.endswith(".vdi"))
        with content.open(inside) as source, unfinished.open("wb") as target:
            shutil.copyfileobj(source, target, 1 << 20)
    unfinished.replace(disk)
    archive.unlink()


async def _make(folder: Path, disk: Path, adapter: str) -> None:
    # The description of a machine that VirtualBox has lost would only be in the way.
    (folder / NAME / f"{NAME}.vbox").unlink(missing_ok=True)
    await _manage(
        *("createvm", "--name", NAME, "--ostype", "Linux26_64", "--register", "--basefolder", str(folder))
    )
    try:
        await _manage(
            *("modifyvm", NAME, "--memory", str(_MEMORY), "--cpus", str(_CPUS), "--firmware", "efi"),
            *("--rtc-use-utc", "on", "--audio-enabled", "off", "--graphicscontroller", "vmsvga"),
            *_network(adapter),
        )
        await _manage("storagectl", NAME, "--name", "SATA", "--add", "sata", "--portcount", "1")
        await _manage("modifymedium", "disk", str(disk), "--resize", str(_DISK))
        await _manage(
            *("storageattach", NAME, "--storagectl", "SATA", "--port", "0", "--device", "0"),
            *("--type", "hdd", "--medium", str(disk)),
        )
    except NotBuilt:
        # Half a machine is of no use, and would be taken for a whole one the next time.
        with contextlib.suppress(NotBuilt):
            await _manage("unregistervm", NAME, "--delete")
        raise


def _network(adapter: str) -> Sequence[str]:
    """In the home network it finds the things at home by itself. If that can't be, it is behind this PC."""
    if adapter:
        return ("--nic1", "bridged", "--bridgeadapter1", adapter)
    return ("--nic1", "nat", "--natpf1", _WAY_IN)


async def _adapter() -> str:
    """The network card through which this PC is in the home network."""
    here = pairing.addresses()[0]
    for card in _blocks(await _manage("list", "bridgedifs")):
        if card.get("IPAddress") == here and card.get("Status", "Up") == "Up":
            return card.get("Name", "")
    return ""


def _blocks(told: str) -> Iterator[dict[str, str]]:
    for block in re.split(r"\r?\n\s*\r?\n", told):
        lines = (line.partition(":") for line in block.splitlines())
        if found := {what.strip(): value.strip() for what, colon, value in lines if colon}:
            yield found


async def _wait(folder: Path, tell: Teller, first_sign: float) -> str:
    tell.say("  Home Assistant が最初の準備をしています。10〜20 分かかることがあります…")
    url = _BEHIND if await _is_behind() else _OPEN
    if url == _OPEN and not await _until_answer(url, first_sign):
        # Some networks take only one computer at each plug.
        tell.say("  家のネットワークからは見つからないので、このパソコンを通してつなぎます…")
        # It goes on running meanwhile: to switch it off now would break what it is just unpacking.
        await _manage("controlvm", NAME, "nic1", "nat")
        await _manage("controlvm", NAME, "natpf1", _WAY_IN)
        url = _BEHIND
    loop = asyncio.get_running_loop()
    end = loop.time() + _FIRST_START
    tries, silence = _TRIES, _Silence(url)
    while loop.time() < end:
        if await is_there(url):
            return url
        if not await is_running():
            tries -= 1
            if not tries or not await _has_died():
                raise NotBuilt("仮想のパソコンが止まりました。もう一度始めてください。")
            log.warning("the machine has died; it is started again")
            await start(folder, url)
        elif await silence.is_too_long():
            await _wake(folder, url)
        await asyncio.sleep(3)
    raise NotBuilt(f"Home Assistant の準備が終わりません。あとで {url} を開いてみてください。")


async def _is_behind() -> bool:
    return 'nic1="nat"' in await _manage("showvminfo", NAME, "--machinereadable")


async def _until_answer(url: str, patience: float) -> bool:
    """Whether anything answers there within that time, even if it is only that it is getting ready."""
    parts = urlsplit(url)
    loop = asyncio.get_running_loop()
    end = loop.time() + patience
    while loop.time() < end:
        try:
            async with asyncio.timeout(4):
                _, writer = await asyncio.open_connection(parts.hostname, parts.port or 80)
            writer.close()
            return True
        except (OSError, TimeoutError):
            await asyncio.sleep(2)
    return False


def _why_not_started(said: str) -> str:
    if re.search(
        r"VERR_(VMX|SVM)_\w*(DISABLED|NO_)|VERR_NEM_NOT_AVAILABLE|VT-x is (disabled|not)|AMD-V is", said
    ):
        return (
            "パソコンの仮想化が切れているので、起動できません。"
            "UEFI（BIOS）の設定で「Intel Virtualization Technology」か「SVM」を有効にしてください。"
        )
    found = re.search(r"error: (.+)", said)
    return f"仮想のパソコンを起動できません: {found[1].strip() if found else said.strip()[-300:]}"


# VirtualBox


async def _manage(*what: str) -> str:
    program = manager()
    if not program:
        raise NotBuilt("VirtualBox がありません。")
    log.info("VirtualBox: %s", " ".join(what))
    return await _run(program, *what, limit=_LIMIT)


async def _run(*command: str, limit: float) -> str:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        async with asyncio.timeout(limit):
            said = (await process.communicate())[0].decode(locale.getencoding(), errors="replace")
    except TimeoutError as error:
        raise NotBuilt(f"{Path(command[0]).stem} が終わりません。") from error
    finally:
        if process.returncode is None:
            process.kill()
    if process.returncode:
        raise NotBuilt(said.strip()[-1000:] or f"{Path(command[0]).stem}: {process.returncode}")
    return said


def _entries() -> Iterator[tuple[str, Path]]:
    """The machines of this name that VirtualBox knows: what it calls each, and where it is described.

    What VirtualBox prints is in an alphabet that may not have the letters of the folder.
    """
    folder = Path(os.environ.get("VBOX_USER_HOME") or Path.home() / ".VirtualBox")
    try:
        content = ElementTree.parse(folder / "VirtualBox.xml")
    except (OSError, ElementTree.ParseError) as error:
        log.warning("the list of VirtualBox can't be read: %s", error)
        return
    for entry in content.iter("{http://www.virtualbox.org/}MachineEntry"):
        file = folder / entry.get("src", "")
        if file.name == f"{NAME}.vbox":
            yield entry.get("uuid", ""), file


def _registered() -> str | None:
    """Where the installer has put it."""
    if sys.platform == "win32":
        import winreg

        with (
            contextlib.suppress(OSError),
            winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Oracle\VirtualBox") as key,
        ):
            return str(winreg.QueryValueEx(key, "InstallDir")[0])
    return None
