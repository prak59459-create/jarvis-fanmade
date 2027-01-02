"""How JARVIS gets into Home Assistant, and how it makes one: with stand-ins for both."""

import asyncio
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn
from urllib.parse import urlsplit

import httpx
import pytest
from a_home import HomeAssistant, come_back

from jarvis import config, downloads
from jarvis.config import load
from jarvis.home import machine, sign_in, terminal
from jarvis.home.link import Refused, Unreachable, visit
from jarvis.home.machine import NotBuilt
from jarvis.home.sign_in import NotConnected
from jarvis.ipad import pairing
from jarvis.tell import OnTerminal


@pytest.fixture
async def ha() -> AsyncIterator[HomeAssistant]:
    async with HomeAssistant().with_pages() as ha:
        yield ha


class Browser:
    """Somebody who signs in on the page that is opened."""

    def __init__(self, **said: str) -> None:
        self.pages: list[str] = []
        self.shown: list[httpx.Response] = []
        self._said = said
        self._visits: list[asyncio.Task[None]] = []

    def open(self, page: str) -> bool:
        async def go() -> None:
            self.shown.append(await asyncio.to_thread(come_back, page, **self._said))

        self.pages.append(page)
        if "redirect_uri" in page:
            self._visits.append(asyncio.create_task(go()))
        return True


def nobody(url: str, token: str) -> NoReturn:
    raise OSError("nobody is there")


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("192.168.1.20", "http://192.168.1.20"),
        (" http://homeassistant.local:8123/ ", "http://homeassistant.local:8123"),
        ("homeassistant.local", "http://homeassistant.local"),
        ("https://home.example.com", "https://home.example.com"),
        ("https://home.example.com:444/lovelace", "https://home.example.com:444"),
        ("http://[fd00::2]:8123", "http://[fd00::2]:8123"),
    ],
)
def test_what_is_typed_becomes_an_address(typed: str, address: str) -> None:
    assert sign_in.address(typed) == address


@pytest.mark.parametrize("typed", ["", "ftp://x", "http://", "http://a b", "http://x:port"])
def test_what_is_no_address(typed: str) -> None:
    with pytest.raises(NotConnected, match="アドレス"):
        sign_in.address(typed)


@pytest.mark.parametrize(
    ("url", "private"),
    [
        ("http://homeassistant.local:8123", True),
        ("http://homeassistant:8123", True),
        ("http://192.168.1.20:8123", True),
        ("http://[fd00::2]:8123", True),
        ("https://home.example.com", True),
        ("http://home.example.com:8123", False),
        ("http://8.8.8.8:8123", False),
    ],
)
def test_a_key_does_not_go_through_the_internet_in_the_clear(url: str, private: bool) -> None:
    assert sign_in.is_private(url) is private


async def test_the_user_signs_in(
    ha: HomeAssistant, kept: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sign_in, "_USUAL", ())
    assert await sign_in.look_for([ha.url, "http://127.0.0.1:9"]) == [ha.url]
    browser = Browser()
    connected = await sign_in.connect(ha.url, browser.open)
    (page,) = browser.pages
    assert page.startswith(f"{ha.url}/auth/authorize?response_type=code&client_id=http%3A%2F%2F127.0.0.1")
    assert connected.url == load().home.url == ha.url
    assert kept == {"home assistant": HomeAssistant.KEY}
    assert ha.keys == ["JARVIS"]
    assert ha.given_back == ["the-first-key"]
    assert "JARVIS とつながりました" in browser.shown[0].text
    assert HomeAssistant.KEY not in (config.home() / "config.toml").read_text("utf-8")

    # There is a key of that name now, so the next one gets another.
    await sign_in.connect(ha.url, Browser().open)
    assert ha.keys[1].startswith("JARVIS 20")

    assert sign_in.disconnect().url == ""
    assert kept == {}


async def test_only_the_browser_that_was_sent_is_let_in(ha: HomeAssistant, kept: dict[str, str]) -> None:
    somebody_else = Browser(state="guessed")
    connecting = asyncio.create_task(sign_in.connect(ha.url, somebody_else.open))
    async with asyncio.timeout(5):
        while not somebody_else.shown:
            await asyncio.sleep(0.01)
    assert somebody_else.shown[0].status_code == 404
    assert not connecting.done()
    connecting.cancel()
    await asyncio.gather(connecting, return_exceptions=True)
    assert kept == {}


@pytest.mark.parametrize(
    ("said", "why"),
    [({"code": ""}, "つなぐのをやめました"), ({"code": "wrong"}, "キーをもらえませんでした")],
)
async def test_the_user_does_not_get_in(
    ha: HomeAssistant, kept: dict[str, str], said: dict[str, str], why: str
) -> None:
    with pytest.raises(NotConnected, match=why):
        await sign_in.connect(ha.url, Browser(**said).open)
    assert kept == {}
    assert load().home.url == ""


async def test_a_home_assistant_that_nobody_has_set_up(ha: HomeAssistant, kept: dict[str, str]) -> None:
    ha.is_set_up = False
    browser = Browser()
    with pytest.raises(NotConnected, match="最初の設定が、まだ終わっていません"):
        await sign_in.connect(ha.url, browser.open)
    assert browser.pages == [ha.url]


async def test_it_is_found_without_its_port(
    ha: HomeAssistant, kept: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sign_in, "PORT", urlsplit(ha.url).port)
    monkeypatch.setattr(sign_in, "_USUAL", ("127.0.0.1",))
    assert await sign_in.look_for() == [ha.url]
    connected = await sign_in.connect("127.0.0.1", Browser().open)
    assert connected.url == ha.url
    # One that was set up since then is not there any more, even if somebody still writes it that way.
    asked: list[str] = []

    async def is_there(url: str) -> bool:
        asked.append(url)
        return url == "http://192.168.1.20"

    monkeypatch.setattr(sign_in, "is_there", is_there)
    monkeypatch.setattr(sign_in, "PORT", 8123)
    with pytest.raises(NotConnected, match=r"http://192\.168\.1\.20 の Home Assistant につながりません"):
        monkeypatch.setattr(sign_in, "open_line", nobody)
        await sign_in.connect("192.168.1.20:8123", Browser().open, "a key")
    assert asked == ["http://192.168.1.20:8123", "http://192.168.1.20"]
    with pytest.raises(NotConnected, match="見つかりません"):
        await sign_in.connect("https://192.168.1.20", Browser().open)


async def test_nothing_is_there(kept: dict[str, str]) -> None:
    with pytest.raises(NotConnected, match="Home Assistant が見つかりません"):
        await sign_in.connect("http://127.0.0.1:9", Browser().open)


async def test_a_key_that_was_made_by_hand(ha: HomeAssistant, kept: dict[str, str]) -> None:
    browser = Browser()
    with pytest.raises(NotConnected, match="このキーを受け付けませんでした"):
        await sign_in.connect(ha.url, browser.open, "another")
    await sign_in.connect(ha.url, browser.open, f" {HomeAssistant.KEY}\n")
    assert (browser.pages, ha.keys) == ([], [])
    assert kept == {"home assistant": HomeAssistant.KEY}


async def test_a_visit(ha: HomeAssistant) -> None:
    async with visit(ha.url, HomeAssistant.KEY) as there:
        things = {thing["id"]: thing for thing in await there.everything()}
        assert things["light.bed"] == {
            "id": "light.bed",
            "name": "シーリングライト",
            "kind": "照明",
            "room": "寝室",
            "open": True,
        }
        await there.open_up(["light.bed"], False)
    assert "light.bed" not in ha.open
    with pytest.raises(Refused, match="もう一度つないで"):
        async with visit(ha.url, "another"):
            pass
    with pytest.raises(Unreachable, match="動いているか"):
        async with visit("http://127.0.0.1:9", HomeAssistant.KEY):
            pass


# Without the window


async def test_the_home_in_the_terminal(
    ha: HomeAssistant,
    kept: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("webbrowser.open", Browser().open)
    assert await terminal.choose(None, [])
    assert "つながっていません" in capsys.readouterr().out
    assert not await terminal.choose("use", ["light.bed"])
    assert "まだつながっていません" in capsys.readouterr().out
    assert await terminal.choose("connect", [ha.url])
    shown = capsys.readouterr().out
    assert "つながりました" in shown
    assert "✓ light.bed                                寝室のシーリングライト（照明）" in shown
    assert await terminal.choose("room", ["寝室"])
    assert "JARVIS がいる部屋: 寝室" in capsys.readouterr().out
    assert await terminal.choose("hide", ["light.bed"])
    assert "    light.bed   " in capsys.readouterr().out
    assert not await terminal.choose("use", ["light.nowhere"])
    assert "ありません: light.nowhere" in capsys.readouterr().out
    assert await terminal.choose("off", [])
    assert (kept, load().home.url) == ({}, "")
    assert not await terminal.choose("connect", ["http://home.example.com"])
    assert "盗み見られる" in capsys.readouterr().out


# A Home Assistant of one's own


class VirtualBox:
    """VirtualBox, as far as JARVIS uses it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, card: str = "192.168.1.5") -> None:
        self.machines: dict[str, dict[str, str]] = {}
        self.running: set[str] = set()
        # Those that were not switched off, but have ended all the same
        self.dead: set[str] = set()
        self.told: list[tuple[str, ...]] = []
        # Which command fails, and with which words
        self.broken: dict[str, str] = {}
        # It does not react to its button.
        self.deaf = False
        # Its network hangs, until it is made anew.
        self.mute = False
        # Where it notes down which machines there are
        self.file = config.home() / "VirtualBox" / "VirtualBox.xml"
        self._card = card
        monkeypatch.setenv("VBOX_USER_HOME", str(self.file.parent))
        monkeypatch.setattr(machine, "manager", lambda: "VBoxManage")
        monkeypatch.setattr(machine, "_run", self._run)
        monkeypatch.setattr(machine, "_says_something", self._says_something)
        monkeypatch.setattr(pairing, "addresses", lambda: ["192.168.1.5"])

    async def _run(self, program: str, *what: str, limit: float) -> str:
        assert program == "VBoxManage"
        self.told.append(what)
        if what[0] in self.broken:
            raise NotBuilt(self.broken[what[0]])
        match what:
            case "list", "vms":
                return "".join(f'"{name}" {{1-2-3}}\r\n' for name in self.machines)
            case "list", "runningvms":
                return "".join(f'"{name}" {{1-2-3}}\r\n' for name in self.running)
            case "list", "bridgedifs":
                return (
                    "Name:            Some VPN\r\nIPAddress:       10.8.0.2\r\nStatus:          Up\r\n\r\n"
                    f"Name:            Realtek 2.5GbE\r\nIPAddress:       {self._card}\r\n"
                    "Status:          Up\r\n\r\n"
                )
            case "createvm", "--name", name, *_, folder:
                written = Path(folder) / name / f"{name}.vbox"
                if written.exists():
                    raise NotBuilt(f"VBoxManage: error: Machine settings file '{written}' already exists")
                written.parent.mkdir(parents=True, exist_ok=True)
                written.write_text("how it is made", encoding="utf-8")
                self.machines[name] = {}
                self._note_down(f'<MachineEntry uuid="{{1-2-3}}" src="{written}"/>')
            case "modifyvm", name, "--natpf1", "delete", _:
                if "natpf1" not in self.machines[name]:
                    raise NotBuilt("VBoxManage: error: Code NS_ERROR_INVALID_ARG")
                del self.machines[name]["natpf1"]
            case "modifyvm", name, *rest:
                assert name not in self.running
                options = [word for word in rest if word.startswith("--")]
                self.machines[name] |= {
                    option.removeprefix("--"): rest[rest.index(option) + 1] for option in options
                }
            case "unregistervm", name, "--delete":
                del self.machines[name]
                self._note_down("")
            case "unregistervm", "{1-2-3}":
                self.machines.clear()
                self._note_down("")
            case "startvm", name, *_:
                self.running.add(name)
                self.dead.discard(name)
                self.mute = False
            case "controlvm", name, "acpipowerbutton" if self.deaf:
                pass
            case "controlvm", name, "nic1" | "natpf1" as part, how:
                assert name in self.running
                self.machines[name][part] = how
            case "controlvm", name, _:
                self.running.discard(name)
            case "showvminfo", name, _:
                state = "running" if name in self.running else "aborted" if name in self.dead else "poweroff"
                about = {**self.machines[name], "VMState": state}
                return "\n".join(f'{what}="{how}"' for what, how in about.items())
        return ""

    async def _says_something(self, url: str) -> bool:
        assert url == "http://127.0.0.1:8123"
        return not self.mute

    def die(self) -> None:
        self.dead |= self.running
        self.running.clear()

    def _note_down(self, entry: str) -> None:
        self.file.parent.mkdir(exist_ok=True)
        self.file.write_text(
            '<?xml version="1.0"?>\n<VirtualBox xmlns="http://www.virtualbox.org/" version="1.12-windows">'
            f"<Global><MachineRegistry>{entry}</MachineRegistry></Global></VirtualBox>",
            encoding="utf-8",
        )


@pytest.fixture
def image(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Home Assistant OS, only a little smaller. What comes back is where it was fetched to."""
    fetched: list[Path] = []

    async def fetch(download: Any, folder: Path, progress: Any) -> None:
        folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
        with zipfile.ZipFile(folder / download.name, "w") as archive:
            archive.writestr("haos_ova.vdi", b"a disk")
        progress(6, 6)
        fetched.append(folder)

    monkeypatch.setattr(downloads, "fetch", fetch)
    return fetched


def answering(monkeypatch: pytest.MonkeyPatch, *urls: str) -> None:
    """Where Home Assistant can be reached once it runs."""

    async def is_there(url: str) -> bool:
        return url in urls

    async def until_answer(url: str, patience: float) -> bool:
        return url in urls

    monkeypatch.setattr(machine, "is_there", is_there)
    monkeypatch.setattr(machine, "_until_answer", until_answer)


async def test_a_machine_is_made(
    home: Path, image: list[Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    box = VirtualBox(monkeypatch)
    answering(monkeypatch, "http://homeassistant.local")
    folder = load().folders.home
    assert await machine.build(folder, OnTerminal()) == "http://homeassistant.local"
    assert image == [folder] == [home / "data" / "home_assistant"]
    assert (folder / "home-assistant.vdi").read_bytes() == b"a disk"
    assert not (folder / machine.IMAGE.name).exists()
    made = box.machines[machine.NAME]
    assert (made["memory"], made["cpus"], made["firmware"]) == ("2048", "2", "efi")
    assert (made["nic1"], made["bridgeadapter1"]) == ("bridged", "Realtek 2.5GbE")
    assert await machine.is_running()
    shown = capsys.readouterr().out
    assert "[4/4] はじめての起動" in shown

    # The second time there is nothing to do but to start it.
    await machine.stop()
    assert not await machine.is_running()
    assert await machine.build(folder, OnTerminal()) == "http://homeassistant.local"
    assert len(image) == 1
    assert "もうあります" in capsys.readouterr().out


@pytest.mark.parametrize("noticed", [True, False])
async def test_the_folder_was_taken_somewhere_else(
    home: Path, image: list[Path], monkeypatch: pytest.MonkeyPatch, noticed: bool
) -> None:
    """All that Home Assistant knows is on the disk, so that is used again."""
    box = VirtualBox(monkeypatch)
    answering(monkeypatch, "http://homeassistant.local")
    await machine.build(load().folders.home, OnTerminal())
    await machine.stop()
    (home / "data" / "home_assistant" / "home-assistant.vdi").write_bytes(b"what was set up")
    new = home / "elsewhere"
    (home / "data" / "home_assistant").rename(new)
    if noticed:
        # VirtualBox lists it as one that it can't find.
        box.machines.clear()
        with pytest.raises(NotBuilt, match="仮想のパソコンがありません"):
            await machine.start(home / "data" / "home_assistant")
    await machine.start(new, "http://127.0.0.1:8123")
    assert len(image) == 1 and await machine.is_running()
    # It can be reached where it was before.
    assert box.machines[machine.NAME]["nic1"] == "nat"
    assert (new / "home-assistant.vdi").read_bytes() == b"what was set up"


async def test_the_home_network_does_not_let_it_in(
    image: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeping = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda seconds: sleeping(0))
    box = VirtualBox(monkeypatch)
    answering(monkeypatch, "http://127.0.0.1:8123")
    assert await machine.build(load().folders.home, OnTerminal()) == "http://127.0.0.1:8123"
    assert box.machines[machine.NAME]["nic1"] == "nat"
    assert box.machines[machine.NAME]["natpf1"] == "jarvis,tcp,127.0.0.1,8123,,80"
    # It was not switched off for that.
    assert [what[0] for what in box.told].count("startvm") == 1 and box.running
    # Without a card of the home network it is behind this PC from the start.
    other = VirtualBox(monkeypatch, card="169.254.1.1")
    assert await machine.build(load().folders.home, OnTerminal()) == "http://127.0.0.1:8123"
    assert not [what for what in other.told if what[0] == "controlvm"]


@pytest.mark.parametrize("dies", [1, 9])
async def test_the_machine_dies_while_it_is_set_up(
    image: list[Path], monkeypatch: pytest.MonkeyPatch, dies: int
) -> None:
    box = VirtualBox(monkeypatch)
    answering(monkeypatch)
    looks = 0

    async def is_there(url: str) -> bool:
        nonlocal looks
        looks += 1
        if looks <= dies:
            box.die()
            # It has forgotten what was changed while it ran.
            box.machines[machine.NAME] |= {"nic1": "bridged"}
            return False
        return url == "http://127.0.0.1:8123" and box.machines[machine.NAME]["nic1"] == "nat"

    monkeypatch.setattr(machine, "is_there", is_there)
    sleeping = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda seconds: sleeping(0))
    if dies == 1:
        assert await machine.build(load().folders.home, OnTerminal()) == "http://127.0.0.1:8123"
        assert box.running and box.machines[machine.NAME]["natpf1"] == "jarvis,tcp,127.0.0.1,8123,,80"
    else:
        with pytest.raises(NotBuilt, match="止まりました"):
            await machine.build(load().folders.home, OnTerminal())


async def test_a_machine_that_has_died_is_started_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machine, "_LOOKS", 0.01)
    box = VirtualBox(monkeypatch)
    box.machines[machine.NAME] = {"nic1": "bridged"}
    online = False
    keeping = asyncio.create_task(machine.keep_up(load().folders.home, "", lambda: not online))

    def started() -> int:
        return [what[0] for what in box.told].count("startvm")

    async with asyncio.timeout(10):
        while started() < 1:
            await asyncio.sleep(0.01)
        box.die()
        while started() < 2:
            await asyncio.sleep(0.01)
        # It was switched off.
        box.running.clear()
        await asyncio.sleep(0.1)
        assert started() == 2
        # Somebody gets through to it, so it is not even looked.
        online = True
        box.die()
        asked = len(box.told)
        await asyncio.sleep(0.05)
        assert len(box.told) - asked <= 1
        # VirtualBox fails again, and then comes back.
        online, box.broken["startvm"] = False, "VBoxManage: error: failed"
        box.dead.add(machine.NAME)
        while started() < 3:
            await asyncio.sleep(0.01)
        del box.broken["startvm"]
        while not box.running:
            await asyncio.sleep(0.01)
    keeping.cancel()
    await asyncio.gather(keeping, return_exceptions=True)


@pytest.mark.parametrize("sleeps", [True, False])
async def test_a_machine_falls_silent(monkeypatch: pytest.MonkeyPatch, sleeps: bool) -> None:
    """The network that VirtualBox plays hangs. A new one is made, and the machine goes on where it was."""
    monkeypatch.setattr(machine, "_LOOKS", 0.01)
    monkeypatch.setattr(machine, "_MUTE", 0.1)
    box = VirtualBox(monkeypatch)
    box.machines[machine.NAME] = {"nic1": "nat"}
    keeping = asyncio.create_task(machine.keep_up(load().folders.home, "http://127.0.0.1:8123", lambda: True))
    async with asyncio.timeout(10):
        while not box.running:
            await asyncio.sleep(0.01)
        # Home Assistant is not ready yet, but something is there.
        await asyncio.sleep(0.3)
        assert [what[0] for what in box.told].count("startvm") == 1
        if not sleeps:
            fails, run = NotBuilt("VBoxManage が終わりません。"), box._run

            async def _run(program: str, *what: str, limit: float) -> str:
                if what[-1] == "savestate":
                    raise fails
                return await run(program, *what, limit=limit)

            monkeypatch.setattr(machine, "_run", _run)
        box.mute = True
        while box.mute:
            await asyncio.sleep(0.01)
    keeping.cancel()
    await asyncio.gather(keeping, return_exceptions=True)
    assert ("controlvm", machine.NAME, "savestate" if sleeps else "poweroff") in box.told
    assert box.running and [what[0] for what in box.told].count("startvm") == 2


async def test_the_machine_falls_silent_while_it_is_set_up(
    image: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    box = VirtualBox(monkeypatch, card="169.254.1.1")
    monkeypatch.setattr(machine, "_MUTE", -1.0)

    async def is_there(url: str) -> bool:
        started = [what[0] for what in box.told].count("startvm")
        box.mute = started < 3
        return started == 3

    monkeypatch.setattr(machine, "is_there", is_there)
    sleeping = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda seconds: sleeping(0))
    assert await machine.build(load().folders.home, OnTerminal()) == "http://127.0.0.1:8123"
    assert box.told.count(("controlvm", machine.NAME, "savestate")) == 2


async def test_what_counts_as_a_word(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machine, "_A_WORD", 0.2)
    answers = b"HTTP/1.1 404 Not Found"

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if answers == b"nothing":
            await asyncio.sleep(1)
        writer.write(answers)
        writer.close()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        assert await machine._says_something(url)
        # The machine is there, but Home Assistant is not.
        answers = b""
        assert await machine._says_something(url)
        answers = b"nothing"
        assert not await machine._says_something(url)
    assert not await machine._says_something(url)


async def test_half_a_machine_is_taken_away(image: list[Path], monkeypatch: pytest.MonkeyPatch) -> None:
    box = VirtualBox(monkeypatch)
    box.broken["storageattach"] = "VBoxManage: error: the disk is locked"
    with pytest.raises(NotBuilt, match="the disk is locked"):
        await machine.build(load().folders.home, OnTerminal())
    assert box.machines == {}


@pytest.mark.parametrize(
    ("said", "told"),
    [
        ("VBoxManage: error: VT-x is disabled in the BIOS (VERR_VMX_MSR_ALL_VMX_DISABLED)", "仮想化が切れて"),
        ("VBoxManage: error: AMD-V is disabled in the BIOS (VERR_SVM_DISABLED)", "仮想化が切れて"),
        (
            "VBoxManage: error: Not enough memory\nVBoxManage: error: Details: code X",
            "起動できません: Not enough memory",
        ),
    ],
)
async def test_the_machine_does_not_start(monkeypatch: pytest.MonkeyPatch, said: str, told: str) -> None:
    box = VirtualBox(monkeypatch)
    box.machines[machine.NAME] = {}
    box.broken["startvm"] = said
    with pytest.raises(NotBuilt, match=told):
        await machine.start(load().folders.home)


async def test_a_machine_that_does_not_listen_is_put_to_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    box = VirtualBox(monkeypatch)
    box.machines[machine.NAME] = {}
    await machine.start(load().folders.home)
    box.deaf = True
    await machine.stop(patience=0.05)
    assert box.told[-1] == ("controlvm", machine.NAME, "savestate")


async def test_without_virtualbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machine, "manager", lambda: None)
    assert not await machine.is_running()
    with pytest.raises(NotBuilt, match="VirtualBox がありません"):
        await machine.start(load().folders.home)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(NotBuilt, match=r"virtualbox\.org"):
        await machine.build(load().folders.home, OnTerminal())


def test_what_speaks_against_it(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    assert "Windows だけ" in machine.trouble(home)
    monkeypatch.setattr("sys.platform", "win32")
    memory = SimpleNamespace(total=4 * 2**30)
    monkeypatch.setattr("psutil.virtual_memory", lambda: memory)
    assert "メモリが足りません" in machine.trouble(home)
    memory.total = 32 * 2**30
    disk = SimpleNamespace(free=5e9)
    monkeypatch.setattr("shutil.disk_usage", lambda folder: disk)
    assert "ディスクの空きが足りません" in machine.trouble(home / "not" / "there" / "yet")
    disk.free = 50e9
    assert machine.trouble(home) == ""


def test_it_goes_where_the_other_big_files_are(tmp_path: Path) -> None:
    config.change({"models_path": str(tmp_path / "big")})
    assert load().folders.home == tmp_path / "big" / "home_assistant"
