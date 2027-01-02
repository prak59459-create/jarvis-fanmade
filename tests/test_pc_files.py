"""The files of the user, in the folders that JARVIS may touch."""

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pytest
from a_computer import Played, do, pc, undo

from jarvis.core.hands import CannotDo, Deed, Leave
from jarvis.pc import moving, windows
from jarvis.pc.files import Files
from jarvis.pc.folders import Allowed, entries, is_secret

__all__ = ["pc"]


@pytest.fixture
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The home of somebody who has a few files."""
    user = tmp_path / "user"
    for name in ("Desktop", "Documents", "Downloads"):
        (user / name).mkdir(parents=True)
    monkeypatch.setattr(windows, "folder", lambda name: user / name.capitalize())
    for name, text in {
        "請求書 12月.pdf": "%PDF",
        "旅行の写真.jpg": "x" * 3000,
        "setup.exe": "MZ",
        "まとめ.txt": "これはまとめです。",
        "仕事/見積もり.xlsx": "PK",
    }.items():
        file = user / "Downloads" / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(text, encoding="utf-8")
    return user


@pytest.fixture
def files(user: Path, pc: Played, home: Path) -> Files:
    return Files(Allowed(lambda: ("desktop", "documents", "downloads", "pictures"), home / "jarvis"))


async def tool(files: Files, name: str, /, **filled_in: object) -> Deed | str:
    (used,) = [tool for tool in files.tools() if tool.name == name]
    return await used.use(filled_in)


async def told(files: Files, name: str, /, **filled_in: object) -> str:
    return (await do(await tool(files, name, **filled_in))).said


def names(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())


# Where JARVIS may go


def test_what_a_place_is_called(files: Files, user: Path) -> None:
    allowed = files.allowed
    # There are no pictures on this computer.
    assert list(allowed.all) == ["デスクトップ", "ドキュメント", "ダウンロード"]
    wanted = user / "Downloads" / "まとめ.txt"
    for said in ("ダウンロード/まとめ.txt", "downloads\\まとめ.txt", str(wanted), "「まとめ.txt」"):
        assert allowed.find(said) == wanted
    assert allowed.short(wanted) == "ダウンロード/まとめ.txt"
    assert allowed.find("ダウンロードフォルダ") == user / "Downloads"


@pytest.mark.parametrize(
    "said",
    [
        "ダウンロード/../../secret.txt",
        "ダウンロード/../../jarvis/config.toml",
        "/etc/passwd",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "\\\\server\\share\\a.txt",
        "~/.ssh/id_rsa",
    ],
)
async def test_nothing_leads_out(files: Files, home: Path, said: str) -> None:
    (home / "secret.txt").write_text("!")
    (home / "jarvis").mkdir()
    (home / "jarvis" / "config.toml").write_text("!")
    with pytest.raises(CannotDo):
        files.allowed.find(said)
    with pytest.raises(CannotDo):
        await tool(files, "write_file", file=said, text="!")


async def test_a_link_leads_nowhere_else(files: Files, user: Path, home: Path) -> None:
    outside = home / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("!")
    try:
        (user / "Desktop" / "door").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Windows lets only developers make links")
    with pytest.raises(CannotDo, match="外にあります"):
        files.allowed.find("デスクトップ/door/secret.txt")
    assert not entries(user / "Desktop")
    assert "見つかりません" in await told(files, "find_files", words="secret")


async def test_jarvis_leaves_itself_alone(user: Path, pc: Played) -> None:
    """Even if the user keeps it in a folder that it may use."""
    own = user / "Documents" / "jarvis"
    own.mkdir()
    (own / "config.toml").write_text("[allow]\n")
    files = Files(Allowed(lambda: ("documents",), own))
    for said in ("ドキュメント/jarvis/config.toml", "ドキュメント/jarvis"):
        with pytest.raises(CannotDo, match="外にあります"):
            files.allowed.find(said)
    assert "見つかりません" in await told(files, "find_files", words="config")


@pytest.mark.parametrize("name", ["a<b.txt", "con", "NUL.txt", "a.txt:hidden", "what?.txt", "com1.log"])
async def test_names_that_windows_does_not_like(files: Files, name: str) -> None:
    with pytest.raises(CannotDo):
        await tool(files, "write_file", file=f"デスクトップ/{name}", text="!")


def test_the_user_may_choose_other_folders(files: Files, user: Path, home: Path) -> None:
    chosen: tuple[str, ...] = ("downloads",)
    allowed = Allowed(lambda: chosen, home / "jarvis")
    with pytest.raises(CannotDo):
        allowed.find(str(user / "Documents"))
    work = home / "仕事"
    work.mkdir()
    chosen = (str(work),)
    assert allowed.find("仕事") == work
    with pytest.raises(CannotDo):
        allowed.find("ダウンロード/まとめ.txt")
    chosen = ()
    assert not Files(allowed).tools() and not Files(allowed).surroundings()


# To look


async def test_files_are_found(files: Files, user: Path) -> None:
    os.utime(user / "Downloads" / "まとめ.txt", (0, 1_000_000))
    said = await told(files, "find_files", words="12月")
    assert said.startswith("1個見つかりました。\n- ダウンロード/請求書 12月.pdf（4 B、")
    assert "見積もり.xlsx" in await told(files, "find_files", kind="表")
    everything = await told(files, "find_files")
    assert "6個見つかりました" in everything
    # The newest comes first, so the old one is the last.
    assert everything.splitlines()[-1].startswith("- ダウンロード/まとめ.txt（27 B、1970/01/12）")
    assert "見つかりません（6個の中を探しました）" in await told(files, "find_files", words="確定申告")


async def test_what_is_in_a_folder(files: Files) -> None:
    said = await told(files, "list_folder", folder="ダウンロード")
    assert "フォルダは1個: 仕事" in said and "ファイルは4個、合わせて3.0 KB" in said
    assert "PDF 1個" in said
    assert await told(files, "list_folder", folder="デスクトップ") == "「デスクトップ」は空です。"
    with pytest.raises(CannotDo, match="フォルダではありません"):
        await tool(files, "list_folder", folder="ダウンロード/まとめ.txt")


async def test_a_long_file_is_read_in_parts(files: Files, user: Path) -> None:
    (user / "Documents" / "本.txt").write_text("あ" * 3500 + "い" * 100, encoding="utf-8")
    first = await told(files, "read_file", file="本.txt")
    assert "1番目の部分（全部で2）" in first and "い" not in first.split(":\n")[1]
    assert (await told(files, "read_file", file="本.txt", part=2)).endswith("い" * 100)
    assert "2番目の部分で終わり" in await told(files, "read_file", file="本.txt", part=3)
    assert next(tool for tool in files.tools() if tool.name == "read_file").outside


async def test_keys_are_not_read(files: Files, user: Path) -> None:
    (user / "Documents" / ".env").write_text("KEY=1")
    assert "読みません" in str(await tool(files, "read_file", file="ドキュメント/.env"))
    assert all(map(is_secret, map(Path, ("id_ed25519", "server.PEM", "家.kdbx", ".env.local"))))
    assert not is_secret(Path("環境.txt"))


# To write


async def test_a_new_file(files: Files, user: Path, pc: Played) -> None:
    deed = await tool(files, "write_file", file="デスクトップ/買い物", text="牛乳\n卵")
    assert isinstance(deed, Deed) and deed.leave is Leave.GIVEN
    done = await do(deed)
    file = user / "Desktop" / "買い物.txt"
    assert done.said == "「デスクトップ/買い物.txt」を作りました。"
    # As the old Notepad likes it
    assert file.read_bytes() == "牛乳\r\n卵\r\n".encode()
    await undo(done)
    assert not file.exists() and file in pc.thrown_away


async def test_more_of_a_file(files: Files, user: Path) -> None:
    """It goes on in the letters and with the ends of lines that it has."""
    file = user / "Desktop" / "古い.txt"
    file.write_bytes("一行目\r\n二行目".encode("cp932"))
    deed = await tool(files, "write_file", file="デスクトップ/古い.txt", text="三行目", append=True)
    assert isinstance(deed, Deed) and deed.leave is Leave.GIVEN
    done = await do(deed)
    assert file.read_bytes() == "一行目\r\n二行目\r\n三行目\r\n".encode("cp932")
    await undo(done)
    assert file.read_bytes() == "一行目\r\n二行目".encode("cp932")
    # There is no such letter in the old way to write.
    await told(files, "write_file", file="デスクトップ/古い.txt", text="☕", append=True)
    assert file.read_text(encoding="utf-8-sig").splitlines() == ["一行目", "二行目", "☕"]


async def test_to_write_over_something_takes_a_yes(files: Files, user: Path) -> None:
    deed = await tool(files, "write_file", file="ダウンロード/まとめ.txt", text="別の話")
    assert isinstance(deed, Deed) and deed.leave is Leave.ASK
    assert deed.question == "「まとめ.txt」を書き換えてもよろしいですか。" and "別の話" in deed.details
    done = await do(deed)
    await undo(done)
    assert (user / "Downloads" / "まとめ.txt").read_text(encoding="utf-8") == "これはまとめです。"
    # So does something that runs when it is opened.
    deed = await tool(files, "write_file", file="デスクトップ/掃除.bat", text="del *")
    assert isinstance(deed, Deed) and deed.leave is Leave.ASK


async def test_what_can_not_be_written(files: Files) -> None:
    assert "作れません" in str(await tool(files, "write_file", file="デスクトップ/a.docx", text="!"))
    assert "長すぎ" in str(await tool(files, "write_file", file="デスクトップ/a.txt", text="!" * 200_001))


async def test_for_excel(files: Files, user: Path) -> None:
    await told(files, "write_file", file="デスクトップ/家計.csv", text="日付,金額\n1/1,500")
    assert (user / "Desktop" / "家計.csv").read_bytes().startswith(b"\xef\xbb\xbf")


async def test_a_new_folder(files: Files, user: Path) -> None:
    done = await do(await tool(files, "make_folder", folder="ドキュメント/旅行/京都"))
    assert (user / "Documents" / "旅行" / "京都").is_dir()
    assert "もうあります" in str(await tool(files, "make_folder", folder="ドキュメント/旅行"))
    assert await undo(done) == "「ドキュメント/旅行/京都」フォルダを消しました。"


# To move


async def test_files_are_moved_and_come_back(files: Files, user: Path) -> None:
    before = names(user)
    deed = await tool(
        files, "move_files", files=["ダウンロード/まとめ.txt", "ダウンロード/仕事"], to="ドキュメント/2026"
    )
    assert isinstance(deed, Deed) and deed.leave is Leave.GIVEN
    assert "ダウンロード/まとめ.txt → ドキュメント/2026/まとめ.txt" in deed.details
    done = await do(deed)
    assert done.said == "2個のファイルを「ドキュメント/2026」に移しました。"
    assert names(user / "Documents") == ["2026/まとめ.txt", "2026/仕事/見積もり.xlsx"]
    await undo(done)
    assert names(user) == before and not (user / "Documents" / "2026").exists()


async def test_nothing_is_written_over(files: Files, user: Path) -> None:
    (user / "Desktop" / "まとめ.txt").write_text("もう一つ", encoding="utf-8")
    await told(files, "move_files", files=["ダウンロード/まとめ.txt"], to="デスクトップ")
    assert names(user / "Desktop") == ["まとめ (2).txt", "まとめ.txt"]
    assert (user / "Desktop" / "まとめ.txt").read_text(encoding="utf-8") == "もう一つ"


async def test_a_new_name(files: Files, user: Path) -> None:
    done = await do(await tool(files, "move_files", files=["請求書 12月.pdf"], new_name="電気代"))
    assert done.said == "「請求書 12月.pdf」の名前を「電気代.pdf」に変えました。"
    assert (user / "Downloads" / "電気代.pdf").exists()
    await undo(done)
    assert (user / "Downloads" / "請求書 12月.pdf").exists()
    for wrong in ("../a.pdf", "a/b.pdf"):
        assert isinstance(await tool(files, "move_files", files=["請求書 12月.pdf"], new_name=wrong), str)


async def test_a_copy(files: Files, user: Path) -> None:
    done = await do(await tool(files, "move_files", files=["まとめ.txt"], to="デスクトップ", copy=True))
    assert done.said == "「まとめ.txt」の写しを「デスクトップ/まとめ.txt」に作りました。"
    assert (user / "Downloads" / "まとめ.txt").exists() and names(user / "Desktop") == ["まとめ.txt"]
    await undo(done)
    assert not names(user / "Desktop")
    await told(files, "move_files", files=["まとめ.txt"], to="ダウンロード", copy=True)
    assert (user / "Downloads" / "まとめ (2).txt").exists()


async def test_many_at_once_take_a_yes(files: Files, user: Path) -> None:
    for number in range(11):
        (user / "Desktop" / f"{number}.txt").touch()
    deed = await tool(
        files, "move_files", files=[f"デスクトップ/{n}.txt" for n in range(11)], to="ドキュメント"
    )
    assert isinstance(deed, Deed) and deed.leave is Leave.ASK
    assert deed.question == "11個のファイルを「ドキュメント」に移してもよろしいですか。"


async def test_what_can_not_be_moved(files: Files) -> None:
    for wrong in (
        {"files": ["ダウンロード"], "to": "ドキュメント"},
        {"files": ["ダウンロード/仕事"], "to": "ダウンロード/仕事/中"},
        {"files": ["まとめ.txt"], "to": "請求書 12月.pdf"},
        {"files": ["まとめ.txt"]},
        {"files": ["まとめ.txt"], "to": "ダウンロード"},
    ):
        assert isinstance(await tool(files, "move_files", **wrong), str)
    with pytest.raises(CannotDo, match="書かれていません"):
        await tool(files, "move_files", files=[], to="ドキュメント")


def test_if_one_fails_all_stay(user: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = names(user)
    downloads, moves = user / "Downloads", shutil.move
    pairs = [(downloads / name, user / "Documents" / "neu" / name) for name in ("まとめ.txt", "setup.exe")]

    def move(old: Path, new: Path) -> object:
        if old.name == "setup.exe":
            raise PermissionError("in use")
        return moves(old, new)

    monkeypatch.setattr(shutil, "move", move)
    with pytest.raises(PermissionError):
        moving.move(pairs)
    assert names(user) == before and not (user / "Documents" / "neu").exists()


async def test_a_folder_is_tidied_up(files: Files, user: Path) -> None:
    for name in ("メモ.lnk", "まだ途中.crdownload"):
        (user / "Downloads" / name).touch()
    before = names(user)
    deed = await tool(files, "tidy_folder", folder="ダウンロード")
    assert isinstance(deed, Deed)
    assert deed.details.startswith("PDF: 1個\nプログラム: 1個\n文書: 1個\n画像: 1個\n")
    done = await do(deed)
    assert done.said == "「ダウンロード」の4個のファイルを種類ごとに分けました。"
    assert names(user / "Downloads") == sorted(
        [
            "PDF/請求書 12月.pdf",
            "まだ途中.crdownload",
            "メモ.lnk",
            "プログラム/setup.exe",
            "仕事/見積もり.xlsx",
            "文書/まとめ.txt",
            "画像/旅行の写真.jpg",
        ]
    )
    await undo(done)
    assert names(user) == before
    assert "もう片付いています" in str(await tool(files, "tidy_folder", folder="ドキュメント"))
    for name in ("setup.exe", "まとめ.txt"):
        os.utime(user / "Downloads" / name, (0, datetime(2025, 3, 5).timestamp()))
    await told(files, "tidy_folder", folder="ダウンロード", by="month")
    assert (user / "Downloads" / "2025-03" / "setup.exe").exists()


async def test_what_lies_about_in_the_downloads(files: Files, user: Path) -> None:
    downloads = user / "Downloads"
    assert files.clutter() == (downloads, 4)
    deed = files.tidy(downloads)
    assert deed
    await do(deed)
    assert files.clutter() == (downloads, 0)
    assert files.tidy(downloads) is None


# To throw away


async def test_to_throw_something_away(files: Files, user: Path, pc: Played) -> None:
    deed = await tool(files, "delete_files", files=["まとめ.txt", "ダウンロード/仕事"])
    assert isinstance(deed, Deed) and deed.sort == "delete"
    assert deed.question == "2個のファイルをごみ箱に入れてもよろしいですか。"
    assert deed.details == "ダウンロード/まとめ.txt\nダウンロード/仕事"
    done = await do(deed)
    assert not (user / "Downloads" / "仕事").exists()
    await undo(done)
    assert (user / "Downloads" / "仕事" / "見積もり.xlsx").exists()
    assert "消せません" in str(await tool(files, "delete_files", files=["ダウンロード"]))


async def test_the_bin(files: Files, pc: Played) -> None:
    with pytest.raises(CannotDo, match="ごみ箱は空です"):
        files.grasp("ごみ箱を空にして")
    await do(await tool(files, "delete_files", files=["まとめ.txt"]))
    deed = files.grasp("ごみ箱を空にして")
    assert deed and deed.sort == "delete" and "元には戻せません" in deed.question
    done = await do(deed)
    assert done.said == "ごみ箱を空にしました。1.5 KB空きました。" and done.undo is None


# To open


async def test_to_open_something(files: Files, user: Path, pc: Played) -> None:
    assert (
        await do(files.grasp("ダウンロードフォルダを開いて"))
    ).said == "ダウンロードフォルダを開きました。"
    await do(files.grasp("ごみ箱を開いて"))
    deed = await tool(files, "open_file", file="旅行の写真.jpg")
    assert isinstance(deed, Deed) and deed.sort == "files"
    await do(deed)
    assert pc.started == [
        str(user / "Downloads"),
        "shell:RecycleBinFolder",
        str(user / "Downloads" / "旅行の写真.jpg"),
    ]
    # Whatever may run is a different matter.
    (user / "Downloads" / "謎.xyz").touch()
    for name in ("setup.exe", "謎.xyz"):
        deed = await tool(files, "open_file", file=f"ダウンロード/{name}")
        assert isinstance(deed, Deed) and deed.sort == "commands" and "実行されます" in deed.question
    assert files.grasp("メモ帳を開いて") is None


@pytest.mark.parametrize(
    ("text", "about_it"),
    [
        ("ダウンロードの中を整理して", True),
        ("昨日の写真を探して", True),
        ("この会議のメモを書いて保存しておいて", True),
        ("請求書のPDFはどこ？", True),
        ("賃貸の契約書に、解約は何か月前までって書いてある？", True),
        ("議事録を読んで、決まったことを教えて", True),
        ("請求書の書き方を教えて", False),
        ("電気をつけて", False),
        ("おすすめの映画を教えて", False),
    ],
)
def test_when_the_expert_gets_these_tools(files: Files, text: str, about_it: bool) -> None:
    assert files.concerns(text) is about_it


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has the real one")
def test_elsewhere_there_is_no_bin() -> None:
    with pytest.raises(CannotDo, match="Windows だけ"):
        windows.recycle([Path("a")])
