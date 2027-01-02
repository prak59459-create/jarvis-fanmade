"""The help with programs: to look through code, to change it, and to run commands."""

import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from a_computer import do, undo

from jarvis import keys
from jarvis.core.hands import CannotDo, Deed, Leave
from jarvis.pc import work
from jarvis.pc.folders import Allowed
from jarvis.pc.work import Work

PYTHON = f'"{sys.executable}"'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    project = tmp_path / "仕事" / "app"
    (project / "node_modules").mkdir(parents=True)
    (project / "main.py").write_bytes(b"def main():\r\n    print('hello')\r\n\r\nmain()\r\n")
    (project / "util.py").write_text("def helper():\n    return 'Hello'\n", encoding="utf-8")
    (project / "node_modules" / "other.js").write_text("hello", encoding="utf-8")
    (project / "logo.png").write_bytes(b"hello\0")
    (project / ".env").write_text("HELLO=1", encoding="utf-8")
    return project


@pytest.fixture
def helper(project: Path, tmp_path: Path) -> Work:
    return Work(Allowed(lambda: (str(project.parent),), tmp_path / "jarvis"))


async def tool(helper: Work, name: str, /, **filled_in: object) -> Deed | str:
    (used,) = [tool for tool in helper.tools() if tool.name == name]
    return await used.use({"folder": "仕事/app"} | filled_in)


async def test_code_is_searched(helper: Work) -> None:
    said = (await do(await tool(helper, "search_code", words="hello"))).said
    assert sorted(said.splitlines()) == ["main.py:2: print('hello')", "util.py:2: return 'Hello'"]
    assert (await do(await tool(helper, "search_code", words="goodbye"))).said == "見つかりません。"


async def test_code_is_changed(helper: Work, project: Path) -> None:
    file = project / "main.py"
    before = file.read_bytes()
    change = {"file": "仕事/app/main.py", "old": "    print('hello')\n", "new": "    print('bye')\n"}
    deed = await tool(helper, "edit_file", **change)
    assert isinstance(deed, Deed) and deed.leave is Leave.ASK
    assert "-     print('hello')" in deed.details and "+     print('bye')" in deed.details
    done = await do(deed)
    assert file.read_bytes() == before.replace(b"hello", b"bye")
    await undo(done)
    assert file.read_bytes() == before
    # Somebody else was quicker.
    file.write_bytes(before + b"# more\r\n")
    with pytest.raises(CannotDo, match="その間に書き換えられました"):
        await do(deed)


async def test_only_one_place_is_changed(helper: Work, project: Path) -> None:
    assert "2か所" in str(
        await tool(helper, "edit_file", file="仕事/app/main.py", old="main()", new="start()")
    )
    assert "0か所" in str(await tool(helper, "edit_file", file="仕事/app/main.py", old="nothing", new="x"))
    (project / "old.txt").write_bytes("古い".encode("cp932"))
    for name in ("old.txt", ".env"):
        answer = await tool(helper, "edit_file", file=f"仕事/app/{name}", old="1", new="2")
        assert "書き換えられ" in str(answer)


async def test_the_state_of_a_repository(helper: Work, project: Path) -> None:
    with pytest.raises(CannotDo, match="リポジトリではありません"):
        await do(await tool(helper, "git_state"))

    def git(*arguments: str) -> None:
        who = ("-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false")
        subprocess.run(["git", *who, *arguments], cwd=project, check=True, capture_output=True)

    git("init", "-b", "main")
    git("add", "util.py")
    git("commit", "-m", "はじめ")
    (project / "util.py").write_text("def helper():\n    return 'Bye'\n", encoding="utf-8")
    # A repository may name a program that shows the differences. It is not run.
    mark = project / "ran.txt"
    git("config", "diff.external", f"{PYTHON} -c \"open(r'{mark}', 'w')\"")
    git("config", "core.fsmonitor", f"{PYTHON} -c \"open(r'{mark}', 'w')\"")
    said = (await do(await tool(helper, "git_state"))).said
    assert "## main" in said and "+    return 'Bye'" in said and "はじめ" in said
    assert not mark.exists()


async def test_a_command(helper: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "secret")
    monkeypatch.setattr(keys, "VARIABLES", {"GROQ_API_KEY"})
    code = "import os; print(os.getcwd(), os.environ.get('GROQ_API_KEY'), 'テスト')"
    deed = await tool(helper, "run_command", command=f'{PYTHON} -c "{code}"')
    assert isinstance(deed, Deed) and deed.sort == "commands" and code in deed.details
    said = (await do(deed)).said
    assert said.startswith("コマンドは成功しました。出力:\n")
    # The keys of JARVIS stay with JARVIS.
    assert "app None テスト" in said
    failed = await tool(helper, "run_command", command=f'{PYTHON} -c "raise SystemExit(3)"')
    assert "失敗しました（終了コード 3）" in (await do(failed)).said
    assert isinstance(await tool(helper, "run_command", command="echo a\necho b"), str)


async def test_a_command_that_does_not_end(
    helper: Work, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is ended with all that it has started."""
    monkeypatch.setattr(work, "_LIMIT", 3.0)
    child = "import time; time.sleep(60)"
    code = f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', '{child}']); print(p.pid, flush=True); p.wait()"
    began = time.monotonic()
    said = (await do(await tool(helper, "run_command", command=f'{PYTHON} -c "{code}"'))).said
    assert "3秒たっても終わらない" in said and time.monotonic() - began < 20
    pid = int(said.splitlines()[-1])
    assert gone_soon(pid)


def gone_soon(pid: int) -> bool:
    for _ in range(50):
        # It may also go between one question and the next.
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.1)
    return False


async def test_a_program_that_is_not_there(project: Path) -> None:
    with pytest.raises(CannotDo, match="入っていないようです"):
        await work.run(["no-such-program"], project, limit=5)


@pytest.mark.parametrize(
    ("text", "about_it"),
    [
        ("このリポジトリの変更をコミットして", True),
        ("Pythonのテストを回して", True),
        ("ログイン関数のバグを直して", True),
        ("コードレスの掃除機を教えて", False),
        ("今日のテレビのプログラムの開始は何時？", False),
        ("旅行のプランを考えて", False),
    ],
)
def test_when_the_expert_gets_these_tools(helper: Work, text: str, about_it: bool) -> None:
    assert helper.concerns(text) is about_it
