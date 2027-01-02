"""JARVIS sets up Home Assistant on a fresh Windows, and then talks to it. See home.yml."""

import asyncio
import contextlib
import os
import sys
import time
from pathlib import Path

import httpx

from jarvis.home import machine, sign_in
from jarvis.home.link import Link, Status
from jarvis.tell import OnTerminal

_ME = "http://127.0.0.1:45671/"


async def user_signs_up(url: str) -> str:
    """What the user does in the browser the first time; returns a key like the one that JARVIS gets."""
    async with httpx.AsyncClient(base_url=url, timeout=60, trust_env=False) as http:
        somebody = {"client_id": _ME, "name": "User", "username": "user", "password": "a-password"}
        made = await http.post("/api/onboarding/users", json={**somebody, "language": "ja"})
        made.raise_for_status()
        given = {
            "grant_type": "authorization_code",
            "code": made.json()["auth_code"],
            "client_id": _ME,
        }
        key = await http.post("/auth/token", data=given)
        key.raise_for_status()
        return str(key.json()["access_token"])


async def watch(folder: Path) -> None:
    """What stands on the screen of the machine, and what it answers. Nobody else sees that."""
    began = time.monotonic()
    said = ""
    while True:
        await asyncio.sleep(20)
        now = f"{time.monotonic() - began:04.0f}"
        with contextlib.suppress(machine.NotBuilt):
            if await machine.is_running():
                await machine._manage("controlvm", machine.NAME, "screenshotpng", str(folder / f"{now}.png"))
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as http:
                answer = await http.get("http://127.0.0.1:8123/manifest.json")
            says = f"{answer.status_code} {answer.text[:80]!r}"
        except httpx.HTTPError as error:
            says = type(error).__name__
        if says != said:
            print(f"    after {now} s: {says}", flush=True)
            said = says


async def main(folder: Path, screens: Path) -> bool:
    if why := machine.trouble(folder):
        print(why)
        return False
    watching = asyncio.create_task(watch(screens))
    try:
        await try_out(folder)
    finally:
        watching.cancel()
    return True


async def try_out(folder: Path) -> None:
    began = time.monotonic()
    url = await machine.build(folder, OnTerminal(), first_sign=60)
    print(f"{url} answers after {time.monotonic() - began:.0f} s")
    link = Link(url, await sign_in._long_lived(url, await user_signs_up(url)))
    running = asyncio.create_task(link.run())
    async with asyncio.timeout(60):
        while link.status is not Status.ONLINE:
            await asyncio.sleep(0.1)
    print(f"connected; {len(await link.everything())} things")
    await link.call("persistent_notification.create", {"message": "JARVIS がつながりました。"})
    running.cancel()
    await fall_silent(folder, url)
    began = time.monotonic()
    await machine.stop()
    print(f"closed down after {time.monotonic() - began:.0f} s")
    began = time.monotonic()
    await start(folder, url)
    print(f"there again after {time.monotonic() - began:.0f} s")
    await move(folder, url, link)


async def fall_silent(folder: Path, url: str) -> None:
    """Nothing comes from the machine any more, as if its network hung, which happens with VirtualBox."""
    if url != machine._BEHIND:
        return
    usual = machine._LOOKS, machine._MUTE
    machine._LOOKS, machine._MUTE = 5.0, 20.0
    began = time.monotonic()
    await machine._manage("controlvm", machine.NAME, "pause")
    assert not await machine._says_something(url)
    await start(folder, url)
    machine._LOOKS, machine._MUTE = usual
    print(f"fell silent, and answers again after {time.monotonic() - began:.0f} s")


async def start(folder: Path, url: str) -> None:
    """Starts it the way JARVIS does, which looks after it until somebody gets through."""
    keeping = asyncio.create_task(machine.keep_up(folder, url, lambda: True))
    try:
        async with asyncio.timeout(1200):
            while not await sign_in.is_there(url):
                assert not keeping.done(), keeping.exception()
                await asyncio.sleep(1)
    finally:
        keeping.cancel()


async def move(folder: Path, url: str, link: Link) -> None:
    """The user takes the folder of JARVIS somewhere else, and starts it there."""
    await machine.stop()
    new = folder.with_name("新しい 家")
    began = time.monotonic()
    while True:
        try:
            await asyncio.to_thread(folder.rename, new)
            break
        except PermissionError:
            # VirtualBox keeps the files open for a moment.
            assert time.monotonic() - began < 120
            await asyncio.sleep(2)
    # For a while VirtualBox goes by what it has read before.
    print(f"moved after {time.monotonic() - began:.0f} s: {await machine._manage('list', 'vms')}")
    began = time.monotonic()
    await start(new, url)
    print(f"{url} answers again after {time.monotonic() - began:.0f} s")
    # The user need not sign up again: the key from before still opens it.
    running = asyncio.create_task(link.run())
    async with asyncio.timeout(120):
        while link.status is not Status.ONLINE:
            await asyncio.sleep(0.1)
    print(f"connected; {len(await link.everything())} things: {await machine._manage('list', 'vms')}")
    running.cancel()


if __name__ == "__main__":
    here = Path(os.environ["RUNNER_TEMP"])
    (here / "screens").mkdir()
    sys.exit(0 if asyncio.run(main(here / "家 の", here / "screens")) else 1)
