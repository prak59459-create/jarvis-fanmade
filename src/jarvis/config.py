"""Settings: the defaults below, changed by config.toml."""

import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from functools import reduce
from pathlib import Path
from typing import Any, get_type_hints

from . import disk, places
from .core.cloud import PROVIDERS
from .gateway.permissions import PERMISSIONS
from .initiative.subjects import SUBJECTS
from .pc.folders import KNOWN


class ConfigError(Exception):
    """config.toml can't be used; the message says why, for the user."""


@dataclass(frozen=True)
class QuickConfig:
    """The small model that stays in RAM and runs on the CPU."""

    model: str = "hf.co/mmnga/sarashina2.2-0.5b-instruct-v0.1-gguf:Q4_K_M"
    threads: int = 4
    context: int = 2048
    timeout: float = 1.5


@dataclass(frozen=True)
class ExpertConfig:
    """The big model on the GPU."""

    model: str = "gemma4:12b-it-qat"
    context: int = 8192
    max_tokens: int = 1024
    temperature: float = 0.6
    keep_loaded: bool = True
    progress_after: float = 8.0
    timeout: float = 120.0
    patience: float = 30.0


@dataclass(frozen=True)
class CloudConfig:
    """AI services on the internet. Each one needs an API key, see `jarvis key`."""

    use: str = "ask"
    first: str = "local"
    services: tuple[str, ...] = tuple(PROVIDERS)
    groq_model: str = ""
    gemini_model: str = ""
    openrouter_model: str = ""
    timeout: float = 20.0
    daily_requests: int = 100
    monthly_dollars: float = 0.0


@dataclass(frozen=True)
class VoiceConfig:
    """Speech output (VOICEVOX)."""

    url: str = "http://127.0.0.1:50021"
    engine_path: str = ""
    speaker: str = "青山龍星"
    style: str = "ノーマル"
    speed: float = 1.1
    pitch: float = 0.0
    intonation: float = 1.0
    volume: float = 1.0
    device: str = ""


@dataclass(frozen=True)
class MicConfig:
    """Speech input."""

    device: str = ""
    threads: int = 1
    sensitivity: float = 0.5
    end_silence: float = 0.6
    idle_after: float = 20.0
    claps: bool = True
    clap_level: float = -40.0


@dataclass(frozen=True)
class IpadConfig:
    """The app on the iPad that shows what JARVIS is doing."""

    use: bool = False
    port: int = 11437


@dataclass(frozen=True)
class HomeConfig:
    """Home Assistant, which knows the things at home. The key for it is kept by Windows."""

    url: str = ""
    # In which room JARVIS is, by the name that it has there
    room: str = ""
    # Whether it is in a virtual machine on this PC, which JARVIS starts when it starts itself
    machine: bool = False


@dataclass(frozen=True)
class AllowConfig:
    """What JARVIS may do: "auto", "ask" or "never"."""

    home: str = "auto"
    locks: str = "ask"
    apps: str = "auto"
    files: str = "auto"
    delete: str = "ask"
    settings: str = "ask"
    power: str = "ask"
    commands: str = "ask"


@dataclass(frozen=True)
class PcConfig:
    """This computer."""

    # In which folders JARVIS may read and write: those that everybody has, by name, or any other by its place
    folders: tuple[str, ...] = tuple(KNOWN)


@dataclass(frozen=True)
class MemoryConfig:
    """What JARVIS keeps in mind for good."""

    # Whether it picks up by itself what the user tells about themself
    learn: bool = True
    # How long it keeps what was said
    days: int = 180
    # The model that knows what means the same in other words. It runs on the CPU.
    model: str = "embeddinggemma:300m-qat-q8_0"
    # The folders whose documents it may use for its answers, by the same names as in PcConfig
    folders: tuple[str, ...] = ()


@dataclass(frozen=True)
class LaterConfig:
    """Timers, alarms, and what is to be done later."""

    # Whether the computer is woken from sleep for them
    wake: bool = True
    # How loud the computer is at least while a timer or an alarm rings, in percent. 0: as loud as it is anyway
    volume: int = 40


@dataclass(frozen=True)
class SuggestConfig:
    """What JARVIS says without having been asked, and when it does not."""

    subjects: tuple[str, ...] = tuple(subject.id for subject in SUBJECTS)
    # From which hour to which it does not speak by itself, whatever the subject. Only danger is always told.
    quiet_from: int = 22
    quiet_to: int = 7
    # How often a day at most, not counting plans and greetings
    most: int = 8


@dataclass(frozen=True)
class BackupConfig:
    """Copies of the memory and the settings, in data/backup."""

    # Whether one is made every day
    daily: bool = True
    # Another folder in which they are, too, such as one on another drive
    also: str = ""


@dataclass(frozen=True)
class WeatherConfig:
    # Such as "東京都 渋谷区". Without it nobody is asked for the weather.
    place: str = ""


@dataclass(frozen=True)
class Folders:
    """Where the big files are: the models, and the programs that run them."""

    speech: Path
    voicevox: Path
    # None: wherever Ollama itself puts them. Its app, if there is one, then uses the same models.
    models: Path | None = None
    ollama: Path | None = None
    # The virtual machine for Home Assistant, if there is one
    home: Path = Path()

    @property
    def usual_models(self) -> Path:
        """Where the models of Ollama are in any case."""
        chosen = os.environ.get("OLLAMA_MODELS")
        return self.models or Path(chosen or Path.home() / ".ollama" / "models")


@dataclass(frozen=True)
class Config:
    ollama_url: str = "http://127.0.0.1:11435"
    models_path: str = ""
    comes_back: bool = True
    quick: QuickConfig = field(default_factory=QuickConfig)
    expert: ExpertConfig = field(default_factory=ExpertConfig)
    cloud: CloudConfig = field(default_factory=CloudConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    mic: MicConfig = field(default_factory=MicConfig)
    ipad: IpadConfig = field(default_factory=IpadConfig)
    weather: WeatherConfig = field(default_factory=WeatherConfig)
    home: HomeConfig = field(default_factory=HomeConfig)
    pc: PcConfig = field(default_factory=PcConfig)
    allow: AllowConfig = field(default_factory=AllowConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    later: LaterConfig = field(default_factory=LaterConfig)
    suggest: SuggestConfig = field(default_factory=SuggestConfig)
    backup: BackupConfig = field(default_factory=BackupConfig)

    @property
    def models(self) -> tuple[str, ...]:
        """The models that Ollama needs to have."""
        return self.quick.model, self.expert.model, self.memory.model

    @property
    def folders(self) -> Folders:
        if not self.models_path:
            data = home() / "data"
            return Folders(data / "models", data / "voicevox_engine", home=data / "home_assistant")
        place = home() / self.models_path
        # The user may have named the folder in which their Ollama has models already.
        models = place if (place / "manifests").is_dir() else place / "ollama"
        return Folders(
            *(place / "speech", place / "voicevox_engine", models, place / "ollama_program"),
            home=place / "home_assistant",
        )


def home() -> Path:
    """The folder with config.toml and data/: the project folder, wherever JARVIS is started from."""
    if chosen := os.environ.get("JARVIS_HOME"):
        return Path(chosen)
    project = Path(__file__).resolve().parents[2]
    return project if (project / "pyproject.toml").exists() else Path.cwd()


def load(path: Path | None = None) -> Config:
    file = path or home() / "config.toml"
    if not file.exists():
        if path:
            raise ConfigError(f"設定ファイルがありません: {path}")
        return Config()
    return _parse(_text_of(file))


def change(values: Mapping[str, object], path: Path | None = None) -> Config:
    """Writes new values into config.toml, and gives the settings that come of it.

    They are named like "voice.speed". The rest of the file, with all its
    comments, stays as it is; what is as usual again becomes a comment.
    Raises ConfigError, and changes nothing, if that is not possible.
    """
    file = path or home() / "config.toml"
    text = before = _text_of(file) if file.exists() else ""
    usual = Config()
    for name, value in values.items():
        text = _with(text, name, value, usual=value == value_of(usual, name))
    try:
        after = _parse(text)
    except ConfigError as error:
        if "読めません" in str(error):
            raise ConfigError("config.toml を書き換えられません。ファイルを直接直してください。") from error
        raise
    if after != _changed(_parse(before), values):
        raise ConfigError("config.toml を書き換えられません。ファイルを直接直してください。")
    disk.write(file, text)
    return after


def value_of(config: Config, name: str) -> object:
    """A setting by its name, such as "voice.speed"."""
    return reduce(getattr, name.split("."), config)


def _changed(config: Config, values: Mapping[str, Any]) -> Config:
    for name, value in values.items():
        section, _, key = name.rpartition(".")
        changed = (
            {key: value} if not section else {section: replace(getattr(config, section), **{key: value})}
        )
        config = replace(config, **changed)
    return config


def _text_of(file: Path) -> str:
    try:
        # utf-8-sig: Windows Notepad can put a byte order mark in front.
        with file.open(encoding="utf-8-sig", newline="") as content:
            return content.read()
    except UnicodeDecodeError as error:
        raise ConfigError(f"{file.name} を読めません: {error}") from error


def _parse(text: str) -> Config:
    try:
        # Python wants its line ends in the short form.
        values = tomllib.loads(text.replace("\r\n", "\n"))
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"config.toml を読めません: {error}") from error
    config = _build(Config, values, "")
    _check(config)
    return config


_HEADING = re.compile(r"\s*\[([^\[\]]+)\]")


def _with(text: str, name: str, value: object, *, usual: bool) -> str:
    """The file with another value in it, in the place where the setting is explained."""
    section, _, key = name.rpartition(".")
    end_of_line = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    headings = {at: found[1].strip() for at, line in enumerate(lines) if (found := _HEADING.match(line))}
    begins = [at + 1 for at, heading in headings.items() if heading == section] if section else [0]
    if not begins:
        lines += ["", f"[{section}]"]
        begins = [len(lines)]
    ends = min((at for at in headings if at >= begins[0]), default=len(lines))
    new = f"{'# ' if usual else ''}{key} = {_written(value)}"
    for mark in (rf"\s*{key}\s*=", rf"#\s*{key}\s*="):
        for at in range(begins[0], ends):
            if re.match(mark, lines[at]):
                lines[at] = new
                return end_of_line.join(lines) + end_of_line
    lines.insert(begins[0], new)
    return end_of_line.join(lines) + end_of_line


def _written(value: object) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case str() if "\\" in value and "'" not in value:
            # In these quotes a Windows path stays readable.
            return f"'{value}'"
        case str():
            return json.dumps(value, ensure_ascii=False)
        case tuple():
            return f"[{', '.join(map(_written, value))}]"
        case _:
            return str(value)


def _build[T](cls: type[T], values: dict[str, Any], where: str) -> T:
    hints = get_type_hints(cls)
    known = [f.name for f in fields(cls)]  # type: ignore[arg-type]
    made: dict[str, Any] = {}
    for key, value in values.items():
        name = f"{where}{key}"
        if key not in known:
            raise ConfigError(
                f"config.toml の {name} という項目はありません（使える項目: {', '.join(known)}）"
            )
        want = hints[key]
        if isinstance(value, dict) and hasattr(want, "__dataclass_fields__"):
            made[key] = _build(want, value, f"{name}.")
        elif want is float and isinstance(value, int) and not isinstance(value, bool):
            made[key] = float(value)
        elif want == tuple[str, ...] and isinstance(value, list) and all(isinstance(v, str) for v in value):
            made[key] = tuple(value)
        elif type(value) is want:
            made[key] = value
        else:
            raise ConfigError(f"config.toml の {name} は{_KIND.get(want, '設定の集まり')}で書いてください")
    return cls(**made)


_KIND = {
    int: "整数",
    float: "数",
    str: '「"」で囲んだ文字',
    bool: " true か false ",
    tuple[str, ...]: ' ["…", "…"] の形',
}


def _check(config: Config) -> None:
    limits: list[tuple[str, float, float, float]] = [
        ("quick.threads", config.quick.threads, 1, 64),
        ("quick.context", config.quick.context, 1024, 32768),
        ("quick.timeout", config.quick.timeout, 0.1, 30),
        ("expert.context", config.expert.context, 2048, 131072),
        ("expert.max_tokens", config.expert.max_tokens, 16, 32768),
        ("expert.temperature", config.expert.temperature, 0, 2),
        ("expert.progress_after", config.expert.progress_after, 1, 600),
        ("expert.timeout", config.expert.timeout, 5, 3600),
        ("expert.patience", config.expert.patience, 3, 3600),
        ("cloud.timeout", config.cloud.timeout, 2, 600),
        ("cloud.daily_requests", config.cloud.daily_requests, 0, 100000),
        ("cloud.monthly_dollars", config.cloud.monthly_dollars, 0, 1000),
        ("voice.speed", config.voice.speed, 0.5, 2),
        ("voice.pitch", config.voice.pitch, -0.15, 0.15),
        ("voice.intonation", config.voice.intonation, 0, 2),
        ("voice.volume", config.voice.volume, 0, 2),
        ("mic.threads", config.mic.threads, 1, 64),
        ("mic.sensitivity", config.mic.sensitivity, 0.1, 0.9),
        ("mic.end_silence", config.mic.end_silence, 0.3, 3),
        ("mic.idle_after", config.mic.idle_after, 0, 86400),
        ("mic.clap_level", config.mic.clap_level, -60, -3),
        ("ipad.port", config.ipad.port, 1024, 65535),
        ("memory.days", config.memory.days, 1, 36500),
        ("later.volume", config.later.volume, 0, 100),
        ("suggest.quiet_from", config.suggest.quiet_from, 0, 23),
        ("suggest.quiet_to", config.suggest.quiet_to, 0, 23),
        ("suggest.most", config.suggest.most, 0, 100),
    ]
    for name, value, low, high in limits:
        if not low <= value <= high:
            raise ConfigError(f"config.toml の {name} は {low:g} から {high:g} の間にしてください")
    cloud = config.cloud
    choices: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
        ("cloud.use", (cloud.use,), ("ask", "auto", "off")),
        ("cloud.first", (cloud.first,), ("local", "cloud", *PROVIDERS)),
        ("cloud.services", cloud.services, tuple(PROVIDERS)),
        ("suggest.subjects", config.suggest.subjects, tuple(subject.id for subject in SUBJECTS)),
        *((f"allow.{p.id}", (getattr(config.allow, p.id),), p.choices) for p in PERMISSIONS),
    ]
    for name, chosen, allowed in choices:
        if not set(chosen) <= set(allowed):
            raise ConfigError(f"config.toml の {name} に使えるのは {', '.join(allowed)} です")
    if config.home.url and not re.fullmatch(r"https?://[^/\s]+(/\S*)?", config.home.url):
        raise ConfigError(
            f"config.toml の home.url の「{config.home.url}」は使えません。"
            '"http://homeassistant.local" のように書いてください'
        )
    for name, folders in (("pc.folders", config.pc.folders), ("memory.folders", config.memory.folders)):
        for folder in folders:
            if folder not in KNOWN and not Path(folder).is_absolute():
                raise ConfigError(
                    f"config.toml の {name} の「{folder}」は使えません。{', '.join(KNOWN)} か、"
                    "'D:\\仕事' のような場所を書いてください"
                )
    if config.backup.also and not Path(config.backup.also).is_absolute():
        raise ConfigError(
            f"config.toml の backup.also の「{config.backup.also}」は使えません。"
            "'E:\\JARVIS' のような場所を書いてください"
        )
    if config.weather.place and not places.find(config.weather.place):
        raise ConfigError(
            f"config.toml の weather.place の「{config.weather.place}」が見つかりません。"
            '"東京都 渋谷区" のように書いてください'
        )
    model = cloud.openrouter_model
    if model and not cloud.monthly_dollars and not model.endswith((":free", "/free")):
        raise ConfigError(
            f"config.toml の cloud.openrouter_model の {model} は有料です。"
            "使うには cloud.monthly_dollars に 1 か月の上限額（ドル）を書いてください"
        )
