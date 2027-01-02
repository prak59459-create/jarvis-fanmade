"""What is on the desk of this computer: its apps and windows, the sound, the browser, and the power switch."""

import asyncio
import logging
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..core.text import fold
from . import media, page, sites, sound, windows
from .apps import App, Apps, belongs, kill, programs, without_the_word_for_it
from .media import Button
from .sound import Level
from .windows import Window
from .words import KEYS, Act, Order, read, searched

log = logging.getLogger(__name__)

# The permissions, see [allow] in config.toml
APPS = "apps"
SETTINGS = "settings"
POWER = "power"

# Time to change one's mind after 「シャットダウンして」
_GRACE = 30
# JARVIS says that the computer goes to sleep before it does.
_LAST_WORDS = 4.0
_MOST_WINDOWS = 30

_BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "zen", "floorp", "waterfox")
# These keys are for the browser. The others work in most apps.
_ONLY_IN_BROWSERS = {
    "新しいタブ",
    "タブを閉じる",
    "閉じたタブを開き直す",
    "次のタブ",
    "前のタブ",
    "前のページに戻る",
    "次のページに進む",
    "再読み込み",
}
_THE_PC = re.compile(
    r"^(?:この)?(?:ぱそこん|pc|ぴーしー|うぃんどうず|windows|こんぴゅーたー?|全体|ますたー|しすてむ)$"
)

# The pages of the settings, by what people call them
_PAGES = {
    "network-wifi": "wi-fi, wifi, ワイファイ, 無線lan, 無線",
    "network": "ネットワーク, インターネット, ネット",
    "bluetooth": "bluetooth, ブルートゥース",
    "display": "ディスプレイ, 画面, モニター, 解像度, 明るさ, 画面の明るさ",
    "nightlight": "夜間モード, ナイトライト, ブルーライト",
    "sound": "サウンド, 音, 音声, スピーカー, マイク, オーディオ",
    "notifications": "通知",
    "powersleep": "電源, スリープ, 省電力",
    "storagesense": "ストレージ, 容量, ディスク",
    "windowsupdate": "windows update, ウィンドウズアップデート, アップデート, 更新",
    "appsfeatures": "アプリ, インストールされているアプリ",
    "defaultapps": "既定のアプリ, デフォルトのアプリ, 規定のアプリ",
    "startupapps": "スタートアップ, スタートアップアプリ",
    "personalization": "個人用設定, テーマ, 色",
    "personalization-background": "壁紙, 背景",
    "printers": "プリンター, プリンタ, スキャナー",
    "mousetouchpad": "マウス",
    "typing": "キーボード, 入力",
    "regionlanguage": "言語",
    "dateandtime": "日付と時刻, 時刻, 日付, 時計",
    "yourinfo": "アカウント, ユーザー",
    "privacy": "プライバシー",
    "about": "バージョン情報, スペック, システム, パソコンの情報",
}
_PAGE_OF = {fold(word): name for name, words in _PAGES.items() for word in words.split(", ")}


class Desk:
    """Does what is asked of the apps, the windows, the sound, the browser and the power switch."""

    own = True
    can = ("アプリとウィンドウの操作", "パソコンの音量と音楽の操作", "Web ページを開くことやブラウザーの操作")
    cannot = ()

    def __init__(self, apps: Apps) -> None:
        self.apps = apps
        # What puts the computer to sleep in a moment
        self._soon: asyncio.Task[None] | None = None

    # What is said

    def grasp(self, text: str) -> Deed | None:
        if order := read(text):
            return self._deed(order)
        if found := searched(text):
            words, where = found
            if site := sites.to_look_in(where):
                return self._look_for(words, site)
        return None

    def concerns(self, text: str) -> bool:
        folded = fold(text)
        return bool(_ABOUT.search(folded)) or (bool(_WANTS.search(folded)) and self._names_one(folded))

    def _names_one(self, folded: str) -> bool:
        """Whether an app or a site is named that this computer has."""
        names = (fold(app.name) for app in self.apps.all)
        return any(len(name) > 2 and name in folded for name in names) or any(
            len(name) > 2 and name in folded for site in sites.ALL if (name := fold(site.name))
        )

    def surroundings(self) -> str:
        # Not what the windows are called: a web page chooses its title itself.
        open_ = list(dict.fromkeys(_app_of(window) for window in _windows()))
        if not open_:
            return ""
        return "パソコンの様子: 開いているアプリは、手前から順に " + "、".join(open_[:_MOST_WINDOWS])

    def _deed(self, order: Order) -> Deed | None:
        match order.act:
            case Act.OPEN:
                return self._open(order.what)
            case Act.CLOSE:
                return self._close(order.what)
            case Act.KILL:
                return self._kill(order.what)
            case Act.FRONT:
                return self._show(order.what)
            case Act.MINIMISE:
                return self._minimise(order.what)
            case Act.DESKTOP:
                return self._desktop()
            case Act.LOUDER | Act.LEVEL | Act.MUTE | Act.UNMUTE | Act.HOW_LOUD:
                return self._sound(order)
            case Act.PLAY | Act.PAUSE | Act.NEXT | Act.PREVIOUS:
                return self._press(Button(order.act.value))
            case Act.WHAT_PLAYS:
                return self._what_plays()
            case Act.KEYS:
                return self._keys(order.what)
            case Act.DARK | Act.LIGHT:
                return self._colours(order.act is Act.DARK)
            case (
                Act.LOCK
                | Act.SCREEN_OFF
                | Act.SCREENSHOT
                | Act.SLEEP
                | Act.SHUT_DOWN
                | Act.RESTART
                | Act.STAY_ON
            ):
                return self._power(order.act)
        return None

    # Apps and windows

    def _open(self, said: str) -> Deed | None:
        """An app, a page of the settings or a web site; one after the other if there are several."""
        if one := self._open_one(said):
            return one
        parts = [part for part in re.split(r"と|、|,", said) if part]
        deeds = [self._open_one(part) for part in parts] if 1 < len(parts) <= 6 else []
        return _all([deed for deed in deeds if deed]) if deeds and None not in deeds else None

    def _open_one(self, said: str) -> Deed | None:
        if (setting := _setting_page(said)) and not self.apps.find(said):
            return self._start(f"ms-settings:{setting}", f"設定の「{_without_settings(said)}」")
        if app := self.apps.find(said):
            return self._open_app(app)
        if site := sites.find(said):
            return self._open_address(site.address, site.name)
        return None

    def _open_app(self, app: App) -> Deed:
        async def do() -> Done:
            there = [window for window in _windows() if belongs(window, app.name, app)]
            if there and fold(app.name) not in _MAKES_ANOTHER and windows.show(there[0]):
                return Done(f"{app.name}を前に出しました。")
            await asyncio.to_thread(windows.start, rf"shell:AppsFolder\{app.id}")
            return Done(f"{app.name}を開きました。")

        return Deed(f"{app.name}を開く", do, APPS)

    def _start(self, what: str, called: str) -> Deed:
        async def do() -> Done:
            await asyncio.to_thread(windows.start, what)
            return Done(f"{called}を開きました。")

        return Deed(f"{called}を開く", do, APPS)

    def _find(self, said: str) -> list[Window]:
        app = self.apps.find(said)
        return [window for window in _windows() if belongs(window, said, app)]

    def _called(self, said: str, found: Sequence[Window]) -> str:
        """What the app is really called: people say 「クローム」."""
        app = self.apps.find(said)
        return app.name if app else _app_of(found[0]) if found else without_the_word_for_it(said)

    def _need(self, said: str) -> tuple[list[Window], str] | None:
        """The windows of an app, and its name. None if there is no such app at all."""
        found = self._find(said)
        if not found and not self.apps.find(said):
            return None
        name = self._called(said, found)
        if not found:
            raise CannotDo(f"{name}は開いていません。")
        return found, name

    def _close(self, said: str) -> Deed | None:
        if (needed := self._need(said)) is None:
            return None
        found, name = needed

        async def do() -> Done:
            for window in found:
                windows.close(window)
            if await _until(lambda: not any(windows.is_there(window) for window in found), 5):
                return Done(f"{name}を閉じました。")
            return Done(
                f"{name}に閉じるように伝えましたが、まだ開いています。保存するか聞かれているかもしれません。"
            )

        return Deed(f"{name}を閉じる", do, APPS)

    def _kill(self, said: str) -> Deed | None:
        found = self._find(said)
        running = programs(said) or [process for window in found for process in programs(window.program)]
        if not running:
            if self.apps.find(said):
                raise CannotDo(f"{self._called(said, [])}は動いていません。")
            return None
        name = self._called(said, found)

        async def do() -> Done:
            gone = await asyncio.to_thread(kill, running)
            if gone < len(running):
                raise CannotDo(f"{name}を終了できませんでした。")
            return Done(f"{name}を強制終了しました。")

        question = f"{name}を強制終了してもよろしいですか。保存していない内容は失われます。"
        return Deed(f"{name}を強制終了する", do, APPS, Leave.ASK, question)

    def _show(self, said: str) -> Deed | None:
        if (needed := self._need(said)) is None:
            return None
        found, name = needed

        async def do() -> Done:
            if not windows.show(found[0]):
                raise CannotDo(f"{name}を前に出せませんでした。")
            return Done(f"{name}を前に出しました。")

        return Deed(f"{name}を前に出す", do, APPS)

    def _minimise(self, said: str) -> Deed | None:
        if (needed := self._need(said)) is None:
            return None
        found, name = needed

        async def do() -> Done:
            for window in found:
                windows.minimise(window)
            return Done(
                f"{name}を最小化しました。", _undo("元の大きさに戻す", lambda: _each(windows.restore, found))
            )

        return Deed(f"{name}を最小化する", do, APPS)

    def _desktop(self) -> Deed:
        async def do() -> Done:
            windows.press("win", "d")
            return Done(
                "デスクトップを表示しました。", _undo("ウィンドウを戻す", lambda: windows.press("win", "d"))
            )

        return Deed("デスクトップを表示する", do, APPS)

    # Sound

    def _sound(self, order: Order) -> Deed | None:
        said = without_the_word_for_it(order.what)
        if said and not _THE_PC.match(fold(said)):
            return self._sound_of(said, order)

        async def look() -> Done:
            now = await asyncio.to_thread(sound.level)
            return Done(
                f"音量は{now.percent}%で、ミュートされています。"
                if now.muted
                else f"音量は{now.percent}%です。"
            )

        async def do() -> Done:
            before = await asyncio.to_thread(sound.level)
            after = _changed(before, order)
            await asyncio.to_thread(sound.set_level, after)
            return Done(
                _told("", before, after), _undo_in_thread("音量を元に戻す", lambda: sound.set_level(before))
            )

        if order.act is Act.HOW_LOUD:
            return Deed("音量を確認する", look, looks=True)
        return Deed(f"パソコンの{_what_changes(order)}", do, APPS)

    def _sound_of(self, said: str, order: Order) -> Deed | None:
        """One app alone."""
        app, there = self.apps.find(said), self._find(said)
        if not app and not there:
            return None
        name = self._called(said, there)

        async def do() -> Done:
            heard = await asyncio.to_thread(sound.of_apps)
            running = {window.program.lower() for window in there} | {
                p.name().lower() for p in programs(said)
            }
            running = {program.removesuffix(".exe") for program in running}
            program = next((program for program in heard if program in running), None)
            if program is None:
                raise CannotDo(f"{name}は、今は音を出していません。")
            before = heard[program]
            if order.act is Act.HOW_LOUD:
                return Done(_told(name, before, before))
            after = _changed(before, order)
            await asyncio.to_thread(sound.set_app, program, after)
            back = _undo_in_thread(f"{name}の音量を元に戻す", lambda: sound.set_app(program, before))
            return Done(_told(name, before, after), back)

        if order.act is Act.HOW_LOUD:
            return Deed(f"{name}の音量を確認する", do, looks=True)
        return Deed(f"{name}の{_what_changes(order)}", do, APPS)

    def _press(self, button: Button) -> Deed:
        what, said, nothing = _BUTTONS[button]

        async def do() -> Done:
            if not await media.press(button):
                raise CannotDo(nothing)
            back = _BACK.get(button)
            return Done(said, self._press(back) if back else None)

        return Deed(what, do, APPS)

    def _what_plays(self) -> Deed:
        async def do() -> Done:
            playing = [one for one in await media.now() if one.title and not one.paused]
            if not playing:
                return Done("今は、何も再生されていません。")
            one = playing[0]
            return Done(f"「{one.title}」{f'、{one.artist}' if one.artist else ''}です。")

        # Whoever has made it has chosen the title.
        return Deed("再生中の曲を調べる", do, looks=True, outside=True)

    # The browser

    def _open_address(self, address: str, called: str) -> Deed:
        async def do() -> Done:
            await asyncio.to_thread(windows.start, address)
            return Done(f"{called}を開きました。")

        return Deed(f"{called}を開く", do, APPS, sends=(address,))

    def _look_for(self, words: str, site: sites.Site, besides: str = "") -> Deed:
        async def do() -> Done:
            await asyncio.to_thread(windows.start, sites.looking_for(site, words))
            return Done(f"{site.name}で「{words}」を検索しました。{besides}")

        return Deed(f"{site.name}で「{words}」を検索する", do, APPS, sends=(words,))

    def _keys(self, what: str) -> Deed:
        async def do() -> Done:
            there = _windows()
            fitting = (
                [w for w in there if w.program.lower() in _BROWSERS] if what in _ONLY_IN_BROWSERS else there
            )
            if not fitting:
                raise CannotDo(
                    "ブラウザーが開いていません。" if there else "開いているウィンドウがありません。"
                )
            if windows.in_front() != fitting[0].handle:
                windows.show(fitting[0])
                await asyncio.sleep(0.2)
            windows.press(*KEYS[what])
            return Done("はい。")

        return Deed(what, do, APPS)

    # The computer itself

    def _colours(self, dark: bool) -> Deed:
        name = "ダークモード" if dark else "ライトモード"

        async def do() -> Done:
            before = await asyncio.to_thread(windows.is_dark)
            await asyncio.to_thread(windows.make_dark, dark)
            back = _undo_in_thread("画面の色を元に戻す", lambda: windows.make_dark(before))
            return Done(f"{name}にしました。", back)

        return Deed(f"{name}にする", do, SETTINGS, question=f"Windows の色を{name}に変えてもよろしいですか。")

    def _power(self, act: Act) -> Deed:
        async def lock() -> Done:
            windows.lock()
            return Done("画面をロックしました。")

        async def screen_off() -> Done:
            windows.turn_screen_off()
            return Done("画面を消しました。マウスを動かすと戻ります。")

        async def screenshot() -> Done:
            return Done(f"スクリーンショットを「{await _take_a_picture()}」に保存しました。")

        async def sleep() -> Done:
            self._soon = asyncio.create_task(_later(_LAST_WORDS, windows.sleep))
            return Done("スリープします。", _undo("スリープをやめる", self._soon.cancel))

        async def shut_down() -> Done:
            again = act is Act.RESTART
            await _shutdown("/r" if again else "/s", "/t", str(_GRACE))
            said = f"{_GRACE}秒後に{'再起動' if again else 'シャットダウン'}します。やめるときは「取り消して」と言ってください。"
            return Done(said, Deed("シャットダウンをやめる", stay_on))

        async def stay_on() -> Done:
            if self._soon:
                self._soon.cancel()
            await _shutdown("/a")
            return Done("取りやめました。")

        match act:
            case Act.LOCK:
                return Deed("画面をロックする", lock, APPS)
            case Act.SCREEN_OFF:
                return Deed("画面を消す", screen_off, APPS)
            case Act.SCREENSHOT:
                return Deed("スクリーンショットを撮る", screenshot, APPS)
            case Act.SLEEP:
                question = "スリープにしてもよろしいですか。"
                return Deed("パソコンをスリープにする", sleep, POWER, question=question, warns=True)
            case Act.RESTART:
                question = "再起動してもよろしいですか。"
                return Deed("パソコンを再起動する", shut_down, POWER, question=question, warns=True)
            case Act.STAY_ON:
                # To stop it takes no yes, whatever it takes to begin.
                return Deed("シャットダウンをやめる", stay_on)
        question = "シャットダウンしてもよろしいですか。"
        return Deed("パソコンをシャットダウンする", shut_down, POWER, question=question, warns=True)

    # For the expert

    def tools(self) -> Sequence[Tool]:
        return (
            Tool(
                "open_app",
                "アプリ、Web サイト、Windows の設定画面を開く。もう開いているアプリは前に出す。",
                self._use_open,
                {"name": _text("「Google Chrome」「メモ帳」「YouTube」「Wi-Fi の設定」など")},
                ("name",),
            ),
            Tool(
                "window",
                "開いているアプリのウィンドウを操作する。close は保存していない内容があれば確認が出る。"
                "kill は反応しないアプリの強制終了。",
                self._use_window,
                {
                    "name": _text("アプリの名前。minimize_all では不要"),
                    "action": {
                        "type": "string",
                        "enum": ["show", "minimize", "close", "kill", "minimize_all"],
                    },
                },
                ("action",),
            ),
            Tool(
                "sound",
                "パソコンの音量と、再生中の音楽や動画を操作する。what_plays は再生中の曲名。",
                self._use_sound,
                {
                    "action": {
                        "type": "string",
                        "enum": [*_SOUND_ACTIONS, *(button.value for button in Button), "what_plays"],
                    },
                    "value": {"type": "integer", "description": "set では 0〜100、up と down では変える量"},
                    "app": _text("一つのアプリの音量だけを変えるときの、アプリの名前"),
                },
                ("action",),
            ),
            Tool(
                "open_page",
                "ブラウザーでページを開くか、サイトの中を検索した画面を開く。address か search のどちらかを書く。",
                self._use_page,
                {
                    "address": _text("https:// で始まるアドレス。確かに知っているものだけ"),
                    "search": _text("探す言葉"),
                    "site": _text("search を探すサイト。Google、YouTube、Amazon など。書かなければ Google"),
                },
            ),
            Tool(
                "read_page",
                "持ち主が今ブラウザーで見ているページの文章を読む。",
                self._use_read,
                # Anybody can write anything on a page.
                outside=True,
            ),
            Tool(
                "browser",
                "前に出ているブラウザーやアプリの、タブ・戻る・スクロールなどの操作。",
                self._use_keys,
                {"action": {"type": "string", "enum": list(KEYS)}},
                ("action",),
            ),
            Tool(
                "computer",
                "パソコン自体の操作。",
                self._use_computer,
                {"action": {"type": "string", "enum": list(_COMPUTER_ACTIONS)}},
                ("action",),
            ),
        )

    async def _use_open(self, filled_in: Mapping[str, Any]) -> Deed | str:
        name = str(filled_in.get("name", ""))
        deed = self._open(name)
        if deed is None and self.apps.is_old:
            await asyncio.to_thread(self.apps.look)
            deed = self._open(name)
        if deed:
            return deed
        like = self.apps.like(name) or [app.name for app in self.apps.all][:60]
        return f"「{name}」は見つかりません。入っているアプリ: {'、'.join(like)}"

    async def _use_window(self, filled_in: Mapping[str, Any]) -> Deed | str:
        name, action = str(filled_in.get("name", "")), filled_in.get("action")
        if action == "minimize_all":
            return self._desktop()
        ways = {"show": self._show, "minimize": self._minimise, "close": self._close, "kill": self._kill}
        if not isinstance(action, str) or action not in ways:
            return f"action は {'、'.join(ways)}、minimize_all のどれかです。"
        there = "、".join(dict.fromkeys(_app_of(window) for window in _windows()))
        return ways[action](name) or f"「{name}」は開いていません。開いているのは: {there or 'ありません'}"

    async def _use_sound(self, filled_in: Mapping[str, Any]) -> Deed | str:
        action, app = str(filled_in.get("action", "")), str(filled_in.get("app") or "")
        if action == "what_plays":
            return self._what_plays()
        if action in list(Button):
            return self._press(Button(action))
        if action not in _SOUND_ACTIONS:
            return "その操作はありません。"
        try:
            value = int(filled_in["value"]) if filled_in.get("value") is not None else None
        except (TypeError, ValueError):
            return "value には数字を書いてください。"
        if action == "set" and value is None:
            return "set には value が要ります。"
        act = _SOUND_ACTIONS[action]
        by = abs(value or 10) * (-1 if action == "down" else 1)
        deed = self._sound(Order(act, app, value if act is Act.LEVEL else by))
        return deed or f"「{app}」というアプリは見つかりません。"

    async def _use_page(self, filled_in: Mapping[str, Any]) -> Deed | str:
        address, words = (str(filled_in.get(key) or "").strip() for key in ("address", "search"))
        if words:
            wanted = str(filled_in.get("site") or "Google")
            site = sites.to_look_in(wanted)
            if site is None:
                return f"「{wanted}」の中は検索できません。site を書かずに、Google で探してください。"
            # The expert has claimed that the music plays.
            return self._look_for(words, site, "開いたのは結果の一覧で、再生や購入はしていません。")
        if not re.fullmatch(r"https?://[^\s\"<>]+", address):
            return "address には https:// で始まるアドレスを書いてください。"
        return self._open_address(address, address if len(address) < 80 else f"{address[:77]}…")

    async def _use_read(self, _: Mapping[str, Any]) -> Deed:
        async def do() -> Done:
            browser = next((w for w in _windows() if w.program.lower() in _BROWSERS), None)
            if browser is None:
                raise CannotDo("ブラウザーが開いていません。")
            return Done(await asyncio.to_thread(page.read, browser))

        return Deed("ブラウザーのページを読む", do, looks=True)

    async def _use_keys(self, filled_in: Mapping[str, Any]) -> Deed | str:
        what = str(filled_in.get("action", ""))
        return self._keys(what) if what in KEYS else f"action は {'、'.join(KEYS)} のどれかです。"

    async def _use_computer(self, filled_in: Mapping[str, Any]) -> Deed | str:
        act = _COMPUTER_ACTIONS.get(str(filled_in.get("action", "")))
        if act is None:
            return f"action は {'、'.join(_COMPUTER_ACTIONS)} のどれかです。"
        return self._colours(act is Act.DARK) if act in (Act.DARK, Act.LIGHT) else self._power(act)


_SOUND_ACTIONS = {
    "up": Act.LOUDER,
    "down": Act.LOUDER,
    "set": Act.LEVEL,
    "mute": Act.MUTE,
    "unmute": Act.UNMUTE,
}
_COMPUTER_ACTIONS = {
    "lock": Act.LOCK,
    "screen_off": Act.SCREEN_OFF,
    "screenshot": Act.SCREENSHOT,
    "dark_mode": Act.DARK,
    "light_mode": Act.LIGHT,
    "sleep": Act.SLEEP,
    "restart": Act.RESTART,
    "shut_down": Act.SHUT_DOWN,
    "cancel_shut_down": Act.STAY_ON,
}
_NOTHING_PLAYS = "再生しているものがありません。"
_BUTTONS = {
    Button.PLAY: ("再生する", "再生します。", "再生できるものが、開いていません。"),
    Button.PAUSE: ("再生を止める", "再生を止めました。", _NOTHING_PLAYS),
    Button.NEXT: ("次の曲にする", "次の曲にしました。", _NOTHING_PLAYS),
    Button.PREVIOUS: ("前の曲に戻す", "前の曲に戻しました。", _NOTHING_PLAYS),
}
_BACK = {
    Button.PLAY: Button.PAUSE,
    Button.PAUSE: Button.PLAY,
    Button.NEXT: Button.PREVIOUS,
    Button.PREVIOUS: Button.NEXT,
}
# Whoever opens one of these wants a new window.
_MAKES_ANOTHER = {
    fold(name)
    for name in ("エクスプローラー", "File Explorer", "ターミナル", "Terminal", "メモ帳", "Notepad")
}

# What the expert should have these tools for, as it is after `fold`
_ABOUT = re.compile(
    r"うぃんどう(?!ず)|ぶらうざ|たぶ(?:を|が|に|の|は|って)|(?:この|今の?|見て(?:い)?る|開いて(?:い)?る|表示して(?:い)?る)(?:うぇぶ)?(?:ぺーじ|さいと|記事|たぶ)"
    r"|すくしょ|すくりーんしょっと|でぃすぷれい|音量|みゅーと|再生|一時停止|(?:曲|音楽|動画).*(?:かけ|流し|止め|飛ばし|戻し|何|誰)"
    r"|(?:ぱそこん|pc|画面).*(?:ろっく|消し|落とし|切っ|すりーぷ|再起動|しゃっとだうん|音|暗く|明るく)|しゃっとだうん|再起動|すりーぷ|だーくもーど|らいともーど"
    r"|(?:あぷり|そふと).*(?:開|ひらい|起動|閉|終了|落と|切り替|立ち上げ|入って)|強制終了(?!し(?:た|ちゃ))"
    r"|げーむ(?:を|は|も)?(?:開い|開け|ひらい|起動|閉じ|とじ|終了|落と|切り替|立ち上げ)"
)
_WANTS = re.compile(
    r"開い|開け|ひらい|起動|立ち上げ|出し|表示|閉じ|とじ|終了|落とし|切り替え|最小化|前に|見せ|検索|探し|調べ|つけ"
)


# Helpers


def _windows() -> list[Window]:
    """What is open, except for JARVIS itself."""
    return [window for window in windows.windows() if window.pid != os.getpid()]


def _app_of(window: Window) -> str:
    """What the user calls the app of a window."""
    if window.program.lower() == "applicationframehost":
        # Apps from the store share this one, and are called what their windows are.
        return window.title
    return window.maker or window.program or window.title


def _setting_page(said: str) -> str | None:
    """「Wi-Fiの設定」 → its page"""
    name = _without_settings(said)
    return _PAGE_OF.get(fold(name)) if name != said else None


def _without_settings(said: str) -> str:
    return re.sub(r"の?設定(?:画面|ページ)?$", "", said)


def _changed(before: Level, order: Order) -> Level:
    match order.act:
        case Act.MUTE:
            return Level(before.percent, True)
        case Act.UNMUTE:
            return Level(before.percent, False)
        case Act.LEVEL:
            return Level(max(0, min(order.value or 0, 100)))
    # Whoever makes it louder wants to hear something.
    by = order.value or 0
    return Level(max(0, min(before.percent + by, 100)), before.muted and by < 0)


def _told(name: str, before: Level, after: Level) -> str:
    whose = f"{name}の" if name else ""
    if after.muted:
        return (
            f"{whose}音を消しました。"
            if before != after
            else f"{whose}音量は{after.percent}%で、ミュートされています。"
        )
    if before == after:
        return f"{whose}音量は{after.percent}%です。"
    return f"{whose}音量を{after.percent}%にしました。"


def _what_changes(order: Order) -> str:
    match order.act:
        case Act.MUTE:
            return "音を消す"
        case Act.UNMUTE:
            return "音を出す"
        case Act.LEVEL:
            return f"音量を{order.value}%にする"
    return "音量を上げる" if (order.value or 0) > 0 else "音量を下げる"


def _undo(what: str, do: Callable[[], object]) -> Deed:
    async def back() -> Done:
        do()
        return Done("元に戻しました。")

    return Deed(what, back, APPS)


def _undo_in_thread(what: str, do: Callable[[], object]) -> Deed:
    async def back() -> Done:
        await asyncio.to_thread(do)
        return Done("元に戻しました。")

    return Deed(what, back, APPS)


def _each(do: Callable[[Window], object], of: Sequence[Window]) -> None:
    for window in of:
        do(window)


def _all(deeds: Sequence[Deed]) -> Deed:
    async def do() -> Done:
        return Done("".join([(await deed.do()).said for deed in deeds]))

    sends = tuple(words for deed in deeds for words in deed.sends)
    return Deed("、".join(deed.what for deed in deeds), do, APPS, sends=sends)


def _text(about: str) -> dict[str, str]:
    return {"type": "string", "description": about}


async def _until(so: Callable[[], bool], limit: float) -> bool:
    end = time.monotonic() + limit
    while not so():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.1)
    return True


async def _later(seconds: float, do: Callable[[], None]) -> None:
    await asyncio.sleep(seconds)
    try:
        await asyncio.to_thread(do)
    except CannotDo as why:
        log.error("%s", why)


async def _shutdown(*arguments: str) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            "shutdown.exe",
            *arguments,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=windows.HIDDEN,
        )
    except OSError as error:
        raise CannotDo("これができるのは Windows だけです。") from error
    if await process.wait():
        raise CannotDo(
            "今は、シャットダウンの予定はありません。" if "/a" in arguments else "Windows に断られました。"
        )


async def _take_a_picture() -> str:
    """Windows itself takes it and puts it where the user has all the others."""
    folder = windows.folder("screenshots") or (windows.folder("pictures") or Path.home()) / "Screenshots"
    before = set(folder.glob("*.png"))
    windows.press("win", "print screen")
    new: list[Path] = []

    def is_there() -> bool:
        new[:] = set(folder.glob("*.png")) - before
        return bool(new)

    if not await _until(is_there, 5):
        raise CannotDo("スクリーンショットを撮れませんでした。")
    return new[0].name
