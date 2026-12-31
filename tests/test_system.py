"""What the computer has, and how busy it is. The GPU is played, because the test machines have none."""

from types import SimpleNamespace

import pynvml
import pytest

from jarvis import system
from jarvis.system import MIB, Gauges, GpuLoad


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """The driver of NVIDIA with one GPU."""
    now = {"percent": 37, "used": 7000}

    def handle(index: int) -> str:
        return f"gpu {index}"

    monkeypatch.setattr(pynvml, "nvmlInit", lambda: None)
    monkeypatch.setattr(pynvml, "nvmlDeviceGetHandleByIndex", handle)
    monkeypatch.setattr(pynvml, "nvmlDeviceGetName", lambda gpu: "GeForce RTX 3060")
    monkeypatch.setattr(
        pynvml, "nvmlDeviceGetUtilizationRates", lambda gpu: SimpleNamespace(gpu=now["percent"])
    )
    monkeypatch.setattr(
        pynvml,
        "nvmlDeviceGetMemoryInfo",
        lambda gpu: SimpleNamespace(used=now["used"] * MIB, total=12288 * MIB),
    )
    monkeypatch.setattr(pynvml, "nvmlDeviceGetTemperature", lambda gpu, sensor: 61)
    return now


def test_how_busy_the_computer_is(driver: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    gauges = Gauges()
    load = gauges.read()
    assert load.gpu == GpuLoad("GeForce RTX 3060", 37, 7000, 12288, 61)
    assert 0 <= load.cpu <= 100 and 0 < load.memory < load.memory_total

    # Whoever looks right after somebody else sees the same.
    driver["percent"] = 99
    assert gauges.read() is load
    monkeypatch.setattr(system, "_FRESH", 0)
    assert (busy := gauges.read().gpu) and busy.percent == 99


def test_a_gpu_that_says_nothing_any_more(driver: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(gpu: object) -> None:
        raise pynvml.NVMLError(pynvml.NVML_ERROR_GPU_IS_LOST)

    gauges = Gauges()
    monkeypatch.setattr(pynvml, "nvmlDeviceGetMemoryInfo", fails)
    load = gauges.read()
    assert load.gpu is None and load.memory_total


def test_without_the_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails() -> None:
        raise pynvml.NVMLError(pynvml.NVML_ERROR_LIBRARY_NOT_FOUND)

    monkeypatch.setattr(pynvml, "nvmlInit", fails)
    assert system.Gauges().read().gpu is None
