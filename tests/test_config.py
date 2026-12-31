import re
import tomllib
from dataclasses import asdict, is_dataclass
from pathlib import Path

import pytest

from jarvis.config import Config, ConfigError, change, load, value_of

PROJECT = Path(__file__).parents[1]


def test_defaults_without_a_file() -> None:
    assert load() == Config()


def test_values_from_the_file(home: Path) -> None:
    (home / "config.toml").write_text(
        '\ufeff[quick]\nthreads = 6\n\n[voice]\nspeaker = "四国めたん"\nspeed = 1\n', encoding="utf-8"
    )
    config = load()
    assert config.quick.threads == 6
    assert (config.voice.speaker, config.voice.speed) == ("四国めたん", 1.0)
    assert config.expert == Config().expert


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[quick]\nthread = 4", r"quick\.thread という項目はありません"),
        ("[qick]\nthreads = 4", "qick という項目はありません"),
        ('[quick]\nthreads = "4"', "quick.threads は整数"),
        ("[quick]\nthreads = 4.5", "quick.threads は整数"),
        ("[quick]\nthreads = true", "quick.threads は整数"),
        ("[quick]\nthreads = 0", "1 から 64"),
        ("[voice]\nspeed = 9", "0.5 から 2"),
        ("[expert]\nkeep_loaded = 1", "true か false"),
        ("quick = 1", "quick は設定の集まり"),
        ("[voice]\nspeaker = 1", 'voice.speaker は「"」で囲んだ文字'),
        ("[quick\n", "読めません"),
        ('[cloud]\nuse = "yes"', "cloud.use に使えるのは ask, auto, off"),
        ('[cloud]\nfirst = "chatgpt"', "cloud.first に使えるのは local, cloud, groq"),
        ('[cloud]\nservices = "groq"', r'cloud.services は \["…", "…"\] の形'),
        ('[cloud]\nservices = ["groq", "chatgpt"]', "cloud.services に使えるのは groq"),
        ('[cloud]\nopenrouter_model = "some/expensive"', "monthly_dollars"),
        ('[weather]\nplace = "どこか"', "「どこか」が見つかりません"),
        ("[ipad]\nport = 80", "ipad.port は 1024 から 65535"),
        ('[allow]\ndelete = "auto"', "allow.delete に使えるのは ask, never"),
        ('[pc]\nfolders = ["仕事"]', "pc.folders の「仕事」は使えません"),
        ('[memory]\nfolders = ["書類"]', "memory.folders の「書類」は使えません"),
        ("[memory]\ndays = 0", "memory.days は 1 から"),
    ],
)
def test_mistakes_are_explained(home: Path, text: str, message: str) -> None:
    (home / "config.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load()


def test_a_file_that_was_asked_for_must_exist(home: Path) -> None:
    with pytest.raises(ConfigError, match="ありません"):
        load(home / "other.toml")


def test_the_example_shows_every_setting_with_its_default() -> None:
    example = (PROJECT / "config.example.toml").read_text(encoding="utf-8")
    sections = [name for name, value in vars(Config()).items() if is_dataclass(value)]
    assert tomllib.loads(example) == {name: {} for name in sections}
    switched_on = re.sub(r"^# (\w+ = )", r"\1", example, flags=re.MULTILINE)
    defaults = asdict(Config())
    defaults["cloud"]["services"] = list(defaults["cloud"]["services"])
    defaults["pc"]["folders"] = list(defaults["pc"]["folders"])
    defaults["memory"]["folders"] = list(defaults["memory"]["folders"])
    assert tomllib.loads(switched_on) == defaults


def test_the_services_and_their_order(home: Path) -> None:
    (home / "config.toml").write_text('[cloud]\nservices = ["gemini", "groq"]\n', encoding="utf-8")
    assert load().cloud.services == ("gemini", "groq")


def test_where_the_big_files_go(home: Path) -> None:
    usual = Config().folders
    assert usual.speech == home / "data" / "models"
    assert (usual.models, usual.ollama) == (None, None)

    big = home / "big"
    chosen = Config(models_path=str(big)).folders
    assert chosen.speech == big / "speech"
    assert chosen.voicevox == big / "voicevox_engine"
    assert chosen.usual_models == chosen.models == big / "ollama"

    # Ollama has models in there already: they are used where they are.
    (big / "manifests").mkdir(parents=True)
    assert Config(models_path=str(big)).folders.models == big


def test_where_ollama_keeps_its_models_by_itself(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    assert Config().folders.usual_models == Path.home() / ".ollama" / "models"
    monkeypatch.setenv("OLLAMA_MODELS", str(home / "mine"))
    assert Config().folders.usual_models == home / "mine"


def test_changing_a_setting_keeps_the_comments(home: Path) -> None:
    example = (PROJECT / "config.example.toml").read_text(encoding="utf-8")
    file = home / "config.toml"
    file.write_text(example, encoding="utf-8")
    changes = {
        "models_path": r"D:\jarvis モデル",
        "voice.speed": 1.3,
        "voice.speaker": "玄野武宏",
        "mic.claps": False,
        "expert.context": 4096,
        "cloud.services": ("gemini", "groq"),
    }
    config = change(changes)
    assert load() == config
    assert {name: value_of(config, name) for name in changes} == changes
    text = file.read_text(encoding="utf-8")
    assert "models_path = 'D:\\jarvis モデル'\n" in text
    assert "# 話す速さ、高さ、抑揚、音量\nspeed = 1.3\n# pitch = 0.0\n" in text
    assert len(text.splitlines()) == len(example.splitlines())
    # As it was, it is a comment again.
    assert change({name: value_of(Config(), name) for name in changes}) == Config()
    assert file.read_text(encoding="utf-8") == example


def test_changing_a_file_that_the_user_has_written(home: Path) -> None:
    file = home / "config.toml"
    file.write_bytes('\ufeff[voice]\r\nstyle = "熱血"  # 元気に\r\n\r\n[mic]\r\ndevice = "USB"\r\n'.encode())
    assert change({"voice.speed": 1.2, "mic.device": "", "cloud.use": "off"}).voice.style == "熱血"
    assert file.read_bytes().decode() == (
        '[voice]\r\nspeed = 1.2\r\nstyle = "熱血"  # 元気に\r\n\r\n[mic]\r\n# device = ""\r\n'
        '\r\n[cloud]\r\nuse = "off"\r\n'
    )
    file.unlink()
    assert change({"voice.speed": 1.2}).voice.speed == 1.2


@pytest.mark.parametrize(
    ("text", "changes", "message"),
    [
        ('[cloud]\nservices = [\n  "groq",\n]\n', {"cloud.services": ("gemini",)}, "ファイルを直接"),
        ("[voice]\nspeed = 1.2\n", {"voice.speed": 9.0}, "voice.speed は 0.5 から 2 の間"),
        ("[voice\n", {"voice.speed": 1.0}, "ファイルを直接"),
    ],
)
def test_a_change_that_is_not_possible(
    home: Path, text: str, changes: dict[str, object], message: str
) -> None:
    file = home / "config.toml"
    file.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        change(changes)
    assert file.read_text(encoding="utf-8") == text
