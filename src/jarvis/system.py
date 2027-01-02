"""What the computer has and how much of it is in use."""

import platform
import shutil
import subprocess
import time
from dataclasses import dataclass
from threading import Lock

import psutil
import pynvml

MIB = 1024**2
# Within so many seconds everybody gets the same reading.
_FRESH = 0.9
# If nobody has looked for so long, it says little about how things are just now.
_LONG_AGO = 10.0


@dataclass(frozen=True)
class Gpu:
    """The first NVIDIA GPU; memory in MiB."""

    name: str
    driver: str
    total: int
    used: int


def gpu() -> Gpu | None:
    program = shutil.which("nvidia-smi")
    if not program:
        return None
    query = "--query-gpu=name,driver_version,memory.total,memory.used"
    try:
        answer = subprocess.run(
            [program, query, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        name, driver, total, used = (part.strip() for part in answer.stdout.splitlines()[0].split(","))
        return Gpu(name, driver, int(total), int(used))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


@dataclass(frozen=True)
class GpuLoad:
    """In percent, MiB and °C."""

    name: str
    percent: int
    memory: int
    memory_total: int
    temperature: int


@dataclass(frozen=True)
class Load:
    """How busy the computer is just now, in percent and MiB."""

    cpu: float
    memory: int
    memory_total: int
    gpu: GpuLoad | None


class Gauges:
    """Reads how busy the computer is, as often as somebody wants to see it."""

    def __init__(self) -> None:
        # Each reading says how busy the CPU has been since the last one.
        psutil.cpu_percent()
        self._gpu = _first_gpu()
        # Several may want to know at once: the window, the iPad, and whoever has just asked.
        self._one_by_one = Lock()
        self._last: Load | None = None
        self._at = time.monotonic()

    def read(self) -> Load:
        """It may take a moment, but only if nobody has looked for a while."""
        with self._one_by_one:
            ago = time.monotonic() - self._at
            if self._last is None or ago > _FRESH:
                self._last = self._look(0.3 if ago > _LONG_AGO else None)
                self._at = time.monotonic()
            return self._last

    def _look(self, takes: float | None) -> Load:
        memory = psutil.virtual_memory()
        return Load(
            psutil.cpu_percent(takes),
            (memory.total - memory.available) // MIB,
            memory.total // MIB,
            self._read_gpu(),
        )

    def _read_gpu(self) -> GpuLoad | None:
        if self._gpu is None:
            return None
        try:
            memory = pynvml.nvmlDeviceGetMemoryInfo(self._gpu)
            return GpuLoad(
                pynvml.nvmlDeviceGetName(self._gpu),
                pynvml.nvmlDeviceGetUtilizationRates(self._gpu).gpu,
                memory.used // MIB,
                memory.total // MIB,
                pynvml.nvmlDeviceGetTemperature(self._gpu, pynvml.NVML_TEMPERATURE_GPU),
            )
        except pynvml.NVMLError:
            return None


def _first_gpu() -> object | None:
    """The handle that the driver of NVIDIA has for it. This is much quicker than to start nvidia-smi."""
    try:
        pynvml.nvmlInit()
        return pynvml.nvmlDeviceGetHandleByIndex(0)  # type: ignore[no-any-return]
    except pynvml.NVMLError:
        return None


def summary() -> str:
    memory = psutil.virtual_memory()
    return (
        f"{platform.system()} {platform.release()} ({platform.version()}) / {platform.processor() or platform.machine()}"
        f" / {psutil.cpu_count(logical=False)} コア {psutil.cpu_count()} スレッド"
        f" / RAM {memory.total / 1024**3:.0f} GB（空き {memory.available / 1024**3:.0f} GB）"
    )


def processes(*names: str) -> list[psutil.Process]:
    """All processes whose program is called like this, with or without .exe."""
    wanted = {name.lower() for name in names}
    return [
        p
        for p in psutil.process_iter(["name"])
        if (p.info["name"] or "").lower().removesuffix(".exe") in wanted
    ]


def memory_of(group: list[psutil.Process]) -> int:
    """The RAM that these processes hold together, in MiB."""
    total = 0
    for process in group:
        try:
            total += process.memory_info().rss
        except psutil.Error:
            continue
    return total // MIB
