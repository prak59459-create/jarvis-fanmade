"""Puts JARVIS together: starts what it needs, keeps it going, and takes it down at the end."""

import asyncio
import logging
import ssl
import sys
import time
from collections.abc import AsyncGenerator, Callable, Coroutine, Mapping, Sequence
from contextlib import AsyncExitStack, aclosing, suppress
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Protocol

import httpx
import numpy as np

from . import agenda, commands, downloads, health, keys, places, services, speed, system, team, weather
from . import config as settings
from .backup import copies
from .backup.daily import Daily
from .config import (
    AllowConfig,
    Config,
    HomeConfig,
    IpadConfig,
    LaterConfig,
    PcConfig,
    SuggestConfig,
    VoiceConfig,
)
from .console import Console
from .core import instant
from .core.cloud import PROVIDERS
from .core.core import Core
from .core.events import (
    Aside,
    EventBus,
    Experts,
    MicrophoneTurned,
    Panel,
    Preferred,
    Problem,
    Recorded,
    Waited,
)
from .core.expert import HERE
from .core.hands import CannotDo, Deed, Leave
from .core.model import ModelError, ModelMissing
from .core.ollama import OllamaModel, client
from .core.pool import Pool
from .core.quick import QuickAI
from .core.router import Consent
from .gateway.gateway import Gateway
from .gateway.record import Entry, Record
from .home import machine, sign_in, view
from .home.home import REFUSED, Home
from .home.link import Link, Status
from .home.things import House
from .initiative.eyes import Eyes
from .initiative.initiative import Initiative
from .initiative.status import Status as WhatGoesOn
from .initiative.wishes import Wishes
from .ipad import pairing
from .ipad.server import Door
from .keys import KeyStoreError
from .memory.archive import Archive
from .memory.history import Past
from .memory.notes import Kind, Note
from .pc import presence
from .pc.computer import Computer
from .pc.machine import Snapshot
from .pc.wake import Waker
from .plugs.line import Line
from .plugs.rack import Rack
from .routines import loud
from .routines import view as later_view
from .routines.routines import Routines
from .routines.rules import Rule, Rules
from .routines.runner import Runner
from .routines.times import length
from .routines.words import Reader
from .routines.world import Around
from .server import Server
from .store import Store
from .voice.listener import Listener, Mode, SpeechToText
from .voice.mouth import Studio
from .voice.reference import Reference
from .voice.sound import Samples, loudness

log = logging.getLogger(__name__)

_HEARTBEAT = 60.0
# A forecast is made every hour or so. If there is none, it is worth another try sooner.
_NEXT_FORECAST, _NEXT_TRY = 900.0, 300.0
_LOOKS_AT_THE_CLOCK = 20.0
# What there is to do on this computer takes Windows.
ON_WINDOWS = sys.platform == "win32"
# After a new start within this time the conversation goes on where it was.
_GOES_ON = 1800.0
# So often at most the screens hear what has changed at home, in seconds.
_HOME_EVERY = 0.2
_TRIES_THE_DOOR = 30.0
# What has stopped by mistake begins again after so many seconds; longer if that happens again and again. Once it
# has gone well for a while, that is forgotten.
_BEGINS_AGAIN = (1.0, 5.0, 30.0, 120.0)
_GOES_WELL = 600.0

_RUN_SETUP = "「準備と点検」（setup.bat）で入れてください。"
_WHO = {HERE: "手元のモデル", "cloud": "クラウドの AI"}
_NOTHING = np.zeros(0, np.float32)


class Screen(Protocol):
    """Where the conversation is shown and typed: the window, or a terminal."""

    # What there is to type besides what is said to JARVIS.
    help: str

    @property
    def interactive(self) -> bool:
        """Whether somebody is typing; False if the input is a file."""

    def note(self, text: str, *, passing: bool = False) -> None:
        """What the user asked to see. A passing note only tells what is going on."""

    def lines(self) -> AsyncGenerator[str]:
        """Each line the user types, until they want to leave."""


@dataclass(frozen=True)
class Kept:
    """What JARVIS has in mind, for a screen."""

    notes: tuple[Note, ...]
    # How many documents can be looked up, and how many are still to be read
    documents: int
    unread: int


class App:
    def __init__(
        self,
        config: Config,
        *,
        voice: bool,
        standby: bool = False,
        screen: Callable[[EventBus], Screen] = Console,
    ) -> None:
        self._config = config
        self._with_voice = voice
        self._begins = Mode.STANDBY if standby else Mode.OPEN
        self._bus = EventBus()
        self._screen = screen(self._bus)
        self._jobs: set[asyncio.Task[None]] = set()
        self._replies: set[asyncio.Task[None]] = set()
        self._listener: Listener | None = None
        self._stt: SpeechToText | None = None
        # The user talks to the iPad. Whatever the microphone of the PC picks up is the same.
        self._elsewhere = False
        self._door = Door(self._bus, self)
        self._open_door: asyncio.Task[None] | None = None
        self._allow = config.allow
        self._sky = weather.Sky()
        self._agenda = agenda.Agenda()
        self._home: Home | None = None
        # The connection to it, and the machine in which it is if that is on this PC
        self._at_home: list[asyncio.Task[None]] = []
        self._home_news: asyncio.TimerHandle | None = None
        self._gauges = system.Gauges()
        self._reach = config.pc
        self._later = config.later
        self.computer = Computer(lambda: self._reach.folders, settings.home(), self._gauges)
        self._own_voice = Reference()
        self._heard = _NOTHING
        self._studio = Studio(
            config, self._own_voice, self._bus, lambda text: self._screen.note(text, passing=True)
        )
        self._mouth = self._studio.mouth
        self._daily = Daily(config.backup, self._tell)
        # The models have to be loaded again, and not only looked after.
        self._ollama_is_new = asyncio.Event()
        self._core: Core
        self._gateway: Gateway
        self._around: Around
        self._routines: Routines
        self._runner: Runner | None = None
        self.initiative: Initiative
        self.archive: Archive
        self._rack: Rack | None = None
        self._pool: Pool
        self._expert_model: OllamaModel

    async def run(self) -> None:
        self._screen.note("JARVIS を起動しています…", passing=True)
        async with AsyncExitStack() as at_end:
            try:
                await self._start(at_end)
                await self._converse()
            finally:
                self._screen.note("終了しています…", passing=True)
                for job in (*self._replies, *self._jobs):
                    job.cancel()
                await asyncio.gather(*self._replies, *self._jobs, return_exceptions=True)

    async def _start(self, at_end: AsyncExitStack[Any]) -> None:
        config, began = self._config, time.perf_counter()
        store, trouble = await asyncio.to_thread(copies.open_memory)
        at_end.callback(store.close)
        store.complain = self._tell
        if trouble:
            self._tell(trouble)
        self._gateway = Gateway(
            Record(store),
            lambda: {sort: Leave(leave) for sort, leave in asdict(self._allow).items()},
            cannot=() if ON_WINDOWS else ("パソコンの操作",),
            noted=lambda: self._bus.publish(Recorded()),
        )
        self._keep_rules(store)
        if ON_WINDOWS:
            self._gateway.parts += self.computer.parts
            self._keep(self.computer.keep_up, "アプリの一覧")
        self._gateway.parts += [self._sky, self._agenda]
        http = await at_end.enter_async_context(client(config.ollama_url))
        server = services.ollama(http, config)
        at_end.callback(server.close)
        models = team.models(http, config)
        self._expert_model = models.expert
        self._remember(at_end, store, models)
        self._look_around(store)
        at_end.push_async_callback(self._unload, models.quick)
        pool = team.pool(config, models, await team.connect(at_end, config), self._tell)
        phrases = instant.fixed_phrases(provider.spoken for provider in pool.services)
        await asyncio.gather(
            *([self._studio.open(at_end, phrases)] if self._with_voice else ()),
            self._wake(server, models.quick),
        )
        core = Core(
            quick=QuickAI(models.quick, config.quick.timeout),
            pool=pool,
            mouth=self._mouth,
            bus=self._bus,
            progress_after=config.expert.progress_after,
            consent=Consent(config.cloud.use),
            first=config.cloud.first,
            hands=self._gateway,
            mind=self.archive.memory,
            on_sleep=self._sleep,
        )
        at_end.push_async_callback(core.stop)
        core.conversation.take_up(self.archive.memory.talks.lately(_GOES_ON))
        self._core, self._pool = core, pool
        self._watch_the_clock(core)
        self._tell_who_there_is()
        self._bus.publish(Preferred(core.first))
        self._look_after(server)
        self._keep(partial(self._keep_loaded, core, models, pool), "モデルの常駐")
        self._spawn(pool.look_around(), "クラウドの AI の確認")
        self._keep(self.archive.run, "記憶の整理")
        self._keep(self._daily.run, "毎日の控え")
        helpers = lambda: [one for one in (server, self._studio.engine) if one]  # noqa: E731
        self._keep(health.Diary(helpers).run, "稼働の記録")
        self._keep(speed.Stopwatch(self._bus).run, "返事の速さの記録")
        if self._with_voice:
            self._keep(self._studio.keep_up, "VOICEVOX の見守り")
            self._keep(self._studio.read, "読み上げ")
            self._listener = await self._open_ears(core)
        waits = self._listener and self._begins is Mode.STANDBY
        core.announce(instant.READY_WHEN_CALLED if waits else instant.READY)
        took = time.perf_counter() - began
        log.info("JARVIS was ready after %.1f s", took)
        self._bus.publish(Waited("start", "jarvis", False, took))
        if self._listener:
            self._listener.mode = self._begins
        else:
            self._bus.publish(MicrophoneTurned(None))
        if place := places.find(self._config.weather.place):
            self._keep(partial(self._watch_the_weather, place), "天気")
        self.connect_home(self._config.home)
        self._rack = Rack(self._keep, self._gateway.parts, self._tell)
        self._rack.plug_in()
        self.let_ipad_in(self._config.ipad)

    def _keep_rules(self, store: Store) -> None:
        """What is to be done later. It is asked first: 「10分後に電気を消して」 is not about the light now."""
        self._around = Around(
            lambda: self._home, self.computer.apps if ON_WINDOWS else None, self._sky, self._knows_the_place
        )
        reader = Reader(self._gateway, self._around, here=self._where, plans=lambda: self._agenda.now)
        self._routines = Routines(Rules(store, self._rules_changed), reader, self._around)
        self._gateway.parts.append(self._routines)

    def _knows_the_place(self) -> bool:
        return bool(self._config.weather.place)

    def _where(self) -> tuple[float, float] | None:
        """Where the sun rises and sets, in degrees."""
        place = places.find(self._config.weather.place)
        return (place.latitude, place.longitude) if place else None

    def _watch_the_clock(self, core: Core) -> None:
        self._runner = Runner(
            *(self._routines.rules, self._around, core),
            waker=Waker(),
            wakes=lambda: self._later.wake,
            loud=lambda: loud.at_least(self._later.volume),
            idle=presence.idle,
            woken=self.initiative.woken,
        )
        self._keep(self._runner.run, "予約の見張り")
        self._keep(partial(self.initiative.run, core), "気づいたことのお知らせ")
        self._show_rules()
        self.initiative.show()

    def _rules_changed(self) -> None:
        self._show_rules()
        if self._runner:
            self._runner.stir()

    def _show_rules(self) -> None:
        shown = later_view.shown(self._routines.rules.all, datetime.now())
        self._bus.publish(Panel("later", shown))

    def _remember(self, at_end: AsyncExitStack[Any], store: Store, models: team.Models) -> None:
        """What JARVIS keeps in mind, and what it can look up on this computer."""
        self.archive = Archive(
            *(store, self._config.memory, settings.home(), self._bus),
            meaning=models.meaning,
            expert=lambda: self._expert_model,
            busy=lambda: bool(self._core.tasks.active) or self._pool.here.crowded_out,
            may_read=lambda: self._allow.files != Leave.REFUSED,
            start_afresh=lambda: self._core.conversation.start_afresh(),
            cleared=self._copy_anew,
        )
        at_end.push_async_callback(self.archive.close)
        self._gateway.parts += self.archive.parts
        for title in self.archive.memory.history.left_undone():
            self._tell(f"「{title}」の途中で止まってしまいました。もう一度頼んでください。")

    def _look_around(self, store: Store) -> None:
        """What JARVIS tells by itself, and what it answers if somebody asks how things are."""
        eyes = Eyes(
            lambda: self._home,
            self._sky,
            self._agenda,
            self.computer if ON_WINDOWS else None,
            knows_the_place=self._knows_the_place,
        )
        self.initiative = Initiative(
            *(store, self._bus, self._config.suggest, self._gateway, self._routines, eyes),
            name=lambda: self.archive.memory.name,
            working=lambda: bool(self._core.tasks.active),
            loud=lambda: loud.at_least(self._later.volume),
        )
        status = WhatGoesOn(
            lambda: self._core.tasks.active,
            lambda: self.archive.memory.history.latest(1),
            self.initiative.report,
        )
        # 「状況は？」 is about everything, and not only about the home.
        self._gateway.parts.insert(0, Wishes(self.initiative, status))

    def set_suggest(self, config: SuggestConfig) -> None:
        self.initiative.config = config
        self.initiative.stir()

    def hush(self, now: bool) -> None:
        """JARVIS does not speak by itself any more today, or may again."""
        self.initiative.hush(self.initiative.next_morning if now else None)

    def allow_again(self, about: str) -> None:
        """What the user did not want to hear of may be told again."""
        self.initiative.allow_again(about)

    async def _wake(self, server: Server, quick: OllamaModel) -> None:
        if not await server.ensure():
            why = "起動しませんでした" if server.command else "入っていません"
            self._tell(f"Ollama が{why}。{_RUN_SETUP}")
            return
        try:
            await quick.load()
        except ModelMissing:
            self._tell(f"即答用のモデル {quick.name} がありません。{_RUN_SETUP}")
        except ModelError as error:
            self._tell(f"即答用のモデルを読み込めません: {error}")

    def _look_after(self, server: Server) -> None:
        """Sees to it that Ollama is there, and that what it was busy with can go on if it was not."""

        async def returned() -> None:
            self._ollama_is_new.set()

        def lost() -> None:
            self._tell(f"Ollama が止まったまま、起動し直せません。{_RUN_SETUP}")

        self._pool.here.keeper = team.OllamaKeeper(server, lambda: self._expert_model)
        self._keep(partial(server.keep_up, returned, lost), "Ollama の見守り")

    async def _keep_loaded(self, core: Core, models: team.Models, pool: Pool) -> None:
        """Keeps the models that answer in memory for as long as JARVIS runs."""
        try:
            for what, model in models.all:
                # That the quick one is missing has shown when it was woken.
                if model is not models.quick and not await model.installed():
                    self._tell(f"{what} {model.name} がありません。{_RUN_SETUP}")
        except ModelError as error:
            log.warning("nothing is known about the models: %s", error)
        before: list[str] = []
        while True:
            now = []
            # The expert first: to make room for it, Ollama may drop the quick model. While it works
            # it stays anyway.
            if self._config.expert.keep_loaded and not core.gpu.taken:
                now.append(await _hold(self._expert_model))
            now.append(await _hold(models.quick))
            await self._check_room(pool)
            if now != before:
                log.info("in memory: %s", " / ".join(now))
            before = now
            with suppress(TimeoutError):
                async with asyncio.timeout(_HEARTBEAT):
                    await self._ollama_is_new.wait()
            self._ollama_is_new.clear()

    async def _check_room(self, pool: Pool) -> None:
        """Tells the user when the model did not fit on the GPU, because that makes it slow."""
        try:
            resident = await self._expert_model.resident()
        except ModelError:
            return
        short = resident is not None and not resident.fits and bool(await _gpu())
        if short and not pool.here.crowded_out:
            self._tell(
                "GPU のメモリが足りず、モデルの一部が CPU で動いているので、答えが遅くなります。"
                "ゲームなどを閉じるか、答える AI をクラウドに切り替えてください。"
            )
        pool.here.crowded_out = short

    async def _open_ears(self, core: Core) -> Listener | None:
        speech = self._config.folders.speech
        if downloads.missing_speech_models(speech):
            self._tell(f"音声認識のモデルがありません。文字で入力できます。{_RUN_SETUP}")
            return None
        config = self._config.mic
        try:
            from .voice.audio import Microphone
            from .voice.claps import ClapDetector
            from .voice.echo import EchoCanceller
            from .voice.stt import ReazonSpeech
            from .voice.vad import Endpointer, SileroVad

            stt = self._stt = await asyncio.to_thread(ReazonSpeech, speech, config.threads)
            microphone = Microphone(config.device, self._tell, self._own_voice)
            vad = SileroVad(speech / downloads.VAD.name, config.sensitivity)
            echo = EchoCanceller(self._own_voice.move)
        except (ImportError, OSError, RuntimeError) as error:
            self._tell(f"マイクを使えないので、文字で入力してください: {error}（{_RUN_SETUP}）")
            return None

        def turned(mode: Mode) -> None:
            core.listening = mode is Mode.OPEN
            self._bus.publish(MicrophoneTurned(mode))

        async def frames() -> AsyncGenerator[tuple[Samples, Samples]]:
            try:
                async with aclosing(microphone.frames()) as blocks:
                    async for near, far in blocks:
                        self._heard = near
                        yield (np.zeros_like(near) if self._elsewhere else near), far
            finally:
                self._heard = _NOTHING

        listener = Listener(
            Endpointer(vad, end_silence=config.end_silence),
            stt,
            self._mouth,
            echo=echo,
            claps=ClapDetector(config.clap_level) if config.claps else None,
            on_heard=lambda text, stopped: core.handle(text, by_voice=True, heard=stopped),
            on_claps=core.attend,
            on_mode=turned,
            busy=lambda: bool(core.tasks.active) or not self._mouth.idle,
            idle_after=config.idle_after,
            expects=core.expects,
        )
        self._keep(partial(listener.run, frames), "音声入力")
        return listener

    async def _converse(self) -> None:
        async with aclosing(self._screen.lines()) as lines:
            async for line in lines:
                if line == "/quit":
                    return
                if found := commands.find(line):
                    command, rest = found
                    try:
                        said = await command.run(self, rest)
                    except Exception as error:
                        log.exception("a command failed: %s", line.partition(" ")[0])
                        self._tell(f"うまくいきませんでした: {error}")
                        continue
                    if said:
                        self._screen.note(said)
                elif line.startswith("/"):
                    self._screen.note(self._screen.help)
                elif line:
                    self.say(line)
                elif not self.quiet():
                    self.switch_microphone(Mode.STANDBY)
        if not self._screen.interactive:
            # The input was a file that has come to its end; the answers have not.
            while self._replies or self._core.tasks.active or not self._mouth.idle:
                await asyncio.sleep(0.1)

    def say(self, text: str) -> None:
        """The user has typed something for JARVIS."""
        self._answer(self._core.handle(text, by_voice=False))

    def _answer(self, reply: Coroutine[Any, Any, None]) -> None:
        job = asyncio.create_task(reply)
        self._replies.add(job)
        job.add_done_callback(self._replies.discard)

    def let_ipad_in(self, config: IpadConfig) -> None:
        """Opens the door for the iPad, or closes it. Whoever was there has to come in again."""
        if self._open_door:
            self._open_door.cancel()
            self._open_door = None
        if config.use:
            self._open_door = self._keep(partial(self._wait_for_ipad, config.port), "iPad との接続")

    async def _wait_for_ipad(self, port: int) -> None:
        told = False
        while True:
            try:
                await self._door.open(pairing.code() or pairing.new_code(), port)
            except KeyStoreError as error:
                self._tell(f"iPad とつなぐためのコードを保存できません: {error}")
                return
            except OSError as error:
                log.warning("the door for the iPad does not open: %s", error)
                if not told:
                    self._tell(
                        f"ポート {port} を開けないので、まだ iPad とつなげません。"
                        "ほかのソフトが使っているなら、config.toml の [ipad] の port を変えてください。"
                    )
                told = True
            # Whoever has it may let go of it.
            await asyncio.sleep(_TRIES_THE_DOOR)

    def listen(self, sound: Samples) -> None:
        """The user has said something to the iPad."""
        self._answer(self._read(sound, time.perf_counter()))

    async def _read(self, sound: Samples, stopped: float) -> None:
        if not self._stt:
            self._tell(f"音声認識を使えないので、iPad の声を聞き取れません。{_RUN_SETUP}")
            return
        if text := (await asyncio.to_thread(self._stt.transcribe, sound)).text:
            await self._core.handle(text, by_voice=True, heard=stopped)
        else:
            self._tell("iPad の声を聞き取れませんでした。もう一度話してください。")

    def overhear(self, now: bool) -> None:
        self._elsewhere = now

    async def load(self) -> dict[str, Any]:
        """How busy the computer is just now."""
        return asdict(await asyncio.to_thread(self._gauges.read))

    async def _watch_the_weather(self, place: places.Place) -> None:
        async with httpx.AsyncClient(verify=ssl.create_default_context()) as http:
            while True:
                try:
                    now = await weather.forecast(http, place)
                except weather.WeatherError:
                    await _pass(_NEXT_TRY)
                    continue
                self._sky.now = now
                self._bus.publish(Panel("weather", now.shown()))
                await _pass(_NEXT_FORECAST)

    def plan(self, plans: list[Any] | None) -> None:
        """The iPad has told what the user has planned."""
        self._agenda.now = None if plans is None else agenda.read(plans)
        self.initiative.stir()

    # The home

    def connect_home(self, config: HomeConfig) -> None:
        """Connects to Home Assistant as it is set, or lets go of it."""
        for job in self._at_home:
            job.cancel()
        self._at_home = []
        if self._home:
            self._gateway.parts.remove(self._home)
            self._home = None
        if config.machine:
            work = self._keep_machine(config.url)
            self._at_home.append(self._spawn(work, "このパソコンの Home Assistant の見守り"))
        key = keys.find(sign_in.KEY) if config.url else None
        if key:
            link = Link(config.url, key, self._home_changed)
            self._home = Home(link, config.room)
            self._gateway.parts.insert(self._gateway.parts.index(self._routines) + 1, self._home)
            self._at_home.append(self._keep(link.run, "家電との接続"))
        self._show_home()

    async def _keep_machine(self, url: str) -> None:
        def missed() -> bool:
            return self._home is None or self._home.link.status is not Status.ONLINE

        try:
            await machine.keep_up(self._config.folders.home, url, missed)
        except machine.NotBuilt as why:
            self._tell(f"このパソコンの Home Assistant を起動できません: {why}")

    def _home_changed(self) -> None:
        """Something is different at home. The screens hear of it, but not of every little step."""
        if self._runner:
            self._runner.stir()
        self.initiative.stir()
        if self._home_news is None:
            later = asyncio.get_running_loop().call_later
            self._home_news = later(_HOME_EVERY, self._show_home)

    def _show_home(self) -> None:
        if self._home_news:
            self._home_news.cancel()
            self._home_news = None
        home = self._home
        self._bus.publish(Panel("home", view.shown(home.link, home.room) if home else view.NOTHING))
        if home and home.link.status is Status.REFUSED:
            self._tell(REFUSED)

    def touch(self, id: str, action: str, value: object = None, agreed: bool = False) -> None:
        """The user has tapped something at home on a screen."""
        self._answer(self._handle(lambda: self._need_home().touch(id, action, value), agreed))

    def _need_home(self) -> Home:
        if self._home is None:
            raise CannotDo("家電はつながっていません。")
        return self._home

    async def _handle(self, find: Callable[[], Deed], agreed: bool) -> None:
        """Does what was tapped. It is seen that it is done, so only what goes wrong is told."""
        try:
            await self._gateway.perform(find(), wish="", agreed=agreed)
        except CannotDo as why:
            self._tell(str(why))
        except Exception as error:
            log.exception("what was tapped has failed")
            self._tell(f"うまくいきませんでした: {error}")

    async def perform(self, deed: Deed, wish: str = "") -> str:
        """Does what somebody has clicked or typed who knows what it is, and returns what there is to say about it.

        Raises CannotDo.
        """
        return (await self._gateway.perform(deed, wish=wish, agreed=True)).said

    def look_at_home_again(self) -> None:
        if self._home:
            self._home.link.look_again()

    async def look_at_computer(self) -> Snapshot:
        """How this computer is doing. It takes a second, but only the first time."""
        return await asyncio.to_thread(self.computer.machine.snapshot)

    async def look_at_network(self) -> str:
        """The same for its network, in a sentence or two. It takes a few seconds."""
        try:
            return await asyncio.to_thread(self.computer.machine.network)
        except CannotDo as why:
            return str(why)

    async def record(self) -> list[tuple[Entry, bool]]:
        """What JARVIS has done, the newest first, and whether it can be taken back."""
        return self._gateway.latest()

    def take_back(self, number: int) -> None:
        self._answer(self._handle(lambda: self.undoing(number), agreed=True))

    def undoing(self, number: int) -> Deed:
        if undo := self._gateway.undo_of(number):
            return undo
        raise CannotDo("それは、もう元に戻せません。")

    def clear_record(self) -> None:
        self._gateway.record.clear()
        self._bus.publish(Recorded())
        self._copy_anew()

    def _copy_anew(self) -> None:
        """What was cleared is not to be in the copies either."""
        with suppress(copies.NoCopy):
            # At once, for JARVIS may end before there is a new one. What goes wrong is told of then.
            copies.forget()
        self._spawn(self._daily.start_over(), "控えの作り直し")

    @property
    def house(self) -> House | None:
        """The things at home, if they are connected."""
        return self._home.link.house if self._home else None

    def plug_in(self, again: str = "") -> None:
        """Takes the tools of others as they stand in mcp.json now. `again`: this one begins anew."""
        if self._rack:
            self._rack.plug_in(again)

    @property
    def plugged(self) -> Mapping[str, Line]:
        """The programs with tools that are to be there, by name. Any thread may look."""
        return self._rack.lines if self._rack else {}

    @property
    def allowed(self) -> AllowConfig:
        return self._allow

    def allow(self, config: AllowConfig) -> None:
        """What JARVIS may do from now on."""
        self._allow = config

    def let_into(self, config: PcConfig) -> None:
        """In which folders JARVIS may read and write from now on."""
        self._reach = config

    def change(self, config: Config) -> None:
        """Takes over what can be set while JARVIS runs: what it may do, what it keeps, and when it speaks up."""
        self.allow(config.allow)
        self.let_into(config.pc)
        self.set_later(config.later)
        self.set_suggest(config.suggest)
        self.archive.change(config.memory)
        self._daily.config = config.backup

    def levels(self) -> tuple[float, float]:
        """How loud it is at the microphone and at the loudspeaker just now, in dB. Any thread may ask."""
        return loudness(self._heard), loudness(self._own_voice.latest())

    def quiet(self) -> bool:
        """Ends what rings, or else what JARVIS is saying; False if it is silent."""
        # Before everything has started nothing can ring either.
        return (self._runner is not None and self._core.calls.hush()) or self._mouth.interrupt()

    def put_off(self, seconds: float) -> None:
        """What rings is to ring again later."""
        if self._core.calls.now:
            self._core.calls.hush(seconds)
            self._bus.publish(Aside(f"{length(seconds)}後に、もう一度お知らせします。"))

    # What is to be done later

    @property
    def rules(self) -> list[Rule]:
        return self._routines.rules.all

    async def plan_later(self, text: str) -> str:
        """「平日の7時に起こして」, written where that can only mean this. Raises CannotDo."""
        if deed := self._routines.grasp(text):
            return await self.perform(deed, text)
        raise CannotDo(
            "いつ何をするのか、分かりませんでした。「平日の7時に起こして」のように書いてください。"
        )

    async def add_rule(self, text: str) -> None:
        """The same from the iPad, where the answer stands in the conversation."""
        try:
            self._bus.publish(Aside(await self.plan_later(text)))
        except CannotDo as why:
            self._tell(str(why))

    def drop_rule(self, number: int) -> None:
        self._answer(self._handle(lambda: self.cancelling(number), agreed=True))

    def cancelling(self, number: int) -> Deed:
        if deed := self._routines.cancel(number):
            return deed
        raise CannotDo("その予約は、もうありません。")

    def pause_rule(self, number: int, now: bool) -> None:
        """It stays there, and does nothing until it is to go on."""
        self._routines.pause(number, now)

    def set_later(self, config: LaterConfig) -> None:
        self._later = config
        if self._runner:
            self._runner.stir()

    # What is kept in mind

    async def kept(self) -> Kept:
        memory = self.archive.memory
        return Kept(tuple(memory.notes.all), *self.archive.documents)

    async def write_down(self, text: str, kind: Kind, *, shared: bool, instead_of: int = 0) -> str:
        """Keeps what the user has written on a screen. Raises CannotDo."""
        return await self.perform(
            self.archive.memory.write_down(text, kind, shared=shared, instead_of=instead_of)
        )

    def forget(self, number: int) -> None:
        self._answer(self._handle(lambda: self.forgetting(number), agreed=True))

    def forgetting(self, number: int) -> Deed:
        memory = self.archive.memory
        if note := memory.notes.find(number):
            return memory.drop(note)
        raise CannotDo("それは、もう忘れています。")

    def forget_all(self) -> None:
        self._answer(self._handle(self.archive.memory.drop_all, agreed=True))

    async def requests(self) -> Sequence[Past]:
        """What the experts were asked, the newest first."""
        return self.archive.memory.history.latest()

    async def halt(self) -> None:
        """Ends the talking and all work."""
        await self._core.stop()
        self._screen.note(instant.STOPPED)

    async def sample(self, config: VoiceConfig) -> None:
        """Lets the user hear how JARVIS would sound. Raises VoiceError if that is not possible."""
        await self._studio.sample(config)

    def choose(self, wish: str) -> bool:
        """Changes who does the work. False if that is not possible, or not known yet."""
        if wish in (HERE, "cloud", *PROVIDERS):
            if missing := self._core.prefer(wish):
                self._tell(missing)
                return False
        elif wish:
            self._spawn(self._change_expert(wish), "モデルの切り替え")
            return False
        return True

    def _tell_who_there_is(self) -> None:
        services = tuple((p.id, p.name) for p in self._pool.services)
        self._bus.publish(Experts(self._expert_model.name, services))

    def who_there_is(self) -> str:
        """Who can answer, for whoever types."""
        core, pool = self._core, self._pool
        first = PROVIDERS[core.first].name if core.first in PROVIDERS else _WHO[core.first]
        others = ["local", *(("cloud", *(p.id for p in pool.services)) if pool.services else ())]
        return (
            f"最初に答えるのは: {first}\n手元のモデル: {pool.here.name}\n"
            f"切り替えるには /model と名前を入力します（{', '.join(others)}、または Ollama のモデル名）"
        )

    def usage(self) -> str:
        """How often the clouds were asked."""
        return self._pool.usage.summary()

    async def _change_expert(self, name: str) -> None:
        """Puts another model on the GPU, until JARVIS ends."""
        core, before = self._core, self._expert_model
        model = team.expert_model(before.http, self._config, name)
        if name == before.name:
            self._screen.note(f"{name} をもう使っています。")
            return
        try:
            if not await model.installed():
                self._tell(f"{name} は入っていません。設定の「AI」で選んで、{_RUN_SETUP}")
                return
            if core.gpu.taken:
                self._tell("今の作業が終わってから切り替えてください。")
                return
            self._screen.note(f"{name} を読み込んでいます…", passing=True)
            self._pool.here.model = self._expert_model = model
            began = time.perf_counter()
            with suppress(ModelMissing):
                await before.unload()
            await model.load()
            core.prefer(HERE)
        except ModelError as error:
            self._pool.here.model = self._expert_model = before
            self._tell(f"{name} を読み込めません: {error}")
            return
        self._screen.note(f"{name} に切り替えました（{time.perf_counter() - began:.1f} 秒）。")
        self._tell_who_there_is()
        await self._check_room(self._pool)

    async def _unload(self, quick: OllamaModel) -> None:
        """Gives the memory back at once instead of after the keep-alive time."""
        for model in (quick, self._expert_model):
            try:
                async with asyncio.timeout(5):
                    await model.unload()
            except (ModelError, TimeoutError) as error:
                log.info("%s was not unloaded: %s", model.name, error)

    def turn_microphone(self, mode: str) -> None:
        if self._listener:
            self._listener.mode = Mode(mode)
        elif self._screen.interactive:
            self._screen.note("マイクは使えません。文字で入力してください。")

    def switch_microphone(self, down: Mode) -> None:
        """Down to this mode, or back to a conversation if that is where it is."""
        now = self._listener.mode if self._listener else down
        self.turn_microphone(Mode.OPEN if now in (down, Mode.OFF) else down)

    def _sleep(self) -> None:
        if self._listener:
            self._listener.mode = Mode.STANDBY

    def _keep(self, work: Callable[[], Coroutine[Any, Any, None]], what: str) -> asyncio.Task[None]:
        """Runs something that is meant to go on until the end. If it stops by mistake, it begins again."""

        async def watch() -> None:
            failed = 0
            while True:
                began = time.monotonic()
                try:
                    await work()
                    return
                except Exception as error:
                    log.exception("%s stopped", what)
                    if time.monotonic() - began > _GOES_WELL:
                        failed = 0
                    if not failed:
                        self._tell(
                            f"{what}が止まったので、やり直しています: {error}（詳しくは data/logs/jarvis.log）"
                        )
                await asyncio.sleep(_BEGINS_AGAIN[min(failed, len(_BEGINS_AGAIN) - 1)])
                failed += 1

        return self._run_beside(watch(), what)

    def _spawn(self, work: Coroutine[Any, Any, None], what: str) -> asyncio.Task[None]:
        """Runs something that comes to an end."""

        async def watch() -> None:
            try:
                await work
            except Exception as error:
                log.exception("%s failed", what)
                self._tell(f"{what}に失敗しました: {error}（詳しくは data/logs/jarvis.log）")

        return self._run_beside(watch(), what)

    def _run_beside(self, work: Coroutine[Any, Any, None], what: str) -> asyncio.Task[None]:
        job = asyncio.create_task(work, name=what)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return job

    def _tell(self, text: str) -> None:
        self._bus.publish(Problem(text))


async def _pass(seconds: float) -> None:
    """Waits so long by the clock on the wall, for it goes on while the computer sleeps; and no longer than today."""
    begun = datetime.now()
    while (now := datetime.now()) - begun < timedelta(seconds=seconds) and now.date() == begun.date():
        await asyncio.sleep(min(_LOOKS_AT_THE_CLOCK, seconds))


async def _hold(model: OllamaModel) -> str:
    """Loads the model, or just lets it stay on; says how that went."""
    try:
        await model.load()
        return str(await model.resident())
    except ModelError as error:
        return f"not {model.name}: {error}"


async def _gpu() -> system.Gpu | None:
    return await asyncio.to_thread(system.gpu)
