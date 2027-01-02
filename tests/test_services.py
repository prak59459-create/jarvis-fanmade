import sys
from pathlib import Path

import pytest

from jarvis import services
from jarvis.config import Config, VoiceConfig
from jarvis.core.ollama import client


def engine_at(path: str) -> Config:
    return Config(voice=VoiceConfig(engine_path=path))


async def test_ollama_runs_where_the_settings_say(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name, path: f"/programs/{name}")
    async with client("http://127.0.0.1:11435") as http:
        server = services.ollama(http, Config())
        assert server.command == ["/programs/ollama", "serve"]
        assert server.environment["OLLAMA_HOST"] == "127.0.0.1:11435"
        # Otherwise the models fill the RAM with what they may need again.
        assert server.environment["LLAMA_ARG_CACHE_RAM"] == "0"
        assert int(server.environment["LLAMA_ARG_CTX_CHECKPOINTS"]) <= 4
        # The models stay where Ollama has them, unless the user wants them somewhere else.
        assert "OLLAMA_MODELS" not in server.environment
        elsewhere = Config(models_path=str(home / "big"))
        assert services.ollama(http, elsewhere).environment["OLLAMA_MODELS"] == str(home / "big" / "ollama")
    # One on another computer can't be started from here.
    async with client("http://192.168.0.5:11434") as http:
        assert services.ollama(http, Config()).command is None
        assert services.voicevox(http, engine_at(sys.executable)).command is None


def test_an_ollama_that_was_put_next_to_the_models(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "_path", lambda: "")
    monkeypatch.setenv("LOCALAPPDATA", str(home / "local"))
    config = Config(models_path=str(home / "big"))
    assert services.ollama_program(config) is None
    program = home / "big" / "ollama_program" / ("ollama.exe" if sys.platform == "win32" else "ollama")
    program.parent.mkdir(parents=True)
    program.touch(0o755)
    assert services.ollama_program(config) == str(program)
    assert services.ollama_program(Config()) is None
    # Its setup tells Windows where it is. From then on it is used, whatever folder the user wants next.
    monkeypatch.setattr(services, "_path", lambda: str(program.parent))
    for config in (Config(), Config(models_path=str(home / "another"))):
        assert Path(services.ollama_program(config) or "") == program


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps this in its registry")
def test_programs_that_came_after_jarvis_was_started(monkeypatch: pytest.MonkeyPatch) -> None:
    import winreg

    monkeypatch.setenv("PATH", r"C:\one")
    monkeypatch.setenv("HERE", r"C:\here")
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (r"%HERE%\two;C:\three", 2))
    assert services._path() == r"C:\one;C:\here\two;C:\three"


async def test_the_command_for_voicevox(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(home / "local"))
    monkeypatch.setenv("PROGRAMFILES", str(home / "programs"))
    async with client("http://127.0.0.1:50021") as http:
        assert services.voicevox(http, Config()).command is None
        app = home / "local/Programs/VOICEVOX/vv-engine/run.exe"
        own = Config().folders.voicevox / ("run.exe" if sys.platform == "win32" else "run")
        chosen = home / "elsewhere" / "run.exe"
        for program, setting in ((app, ""), (own, ""), (chosen, str(chosen))):
            program.parent.mkdir(parents=True)
            program.touch()
            assert services.voicevox(http, engine_at(setting)).command == [
                str(program),
                "--host",
                "127.0.0.1",
                "--port",
                "50021",
            ]
        # A path that is wrong must not lead to some other program.
        assert services.voicevox(http, engine_at(str(home / "nowhere.exe"))).command is None
