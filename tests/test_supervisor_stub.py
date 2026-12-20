import importlib
import sys
from collections.abc import Iterator
from types import ModuleType

import pytest

from matrixbox_simulator.device.run_app import STUB_DIR


@pytest.fixture(scope="module")
def supervisor() -> Iterator[ModuleType]:
    sys.path.insert(0, str(STUB_DIR))
    try:
        yield importlib.import_module("supervisor")
    finally:
        sys.path.remove(str(STUB_DIR))


def test_ticks_ms_counts_milliseconds(supervisor, monkeypatch) -> None:
    clock = iter([10.0, 10.25])
    monkeypatch.setattr(supervisor.time, "monotonic", lambda: next(clock))

    first = supervisor.ticks_ms()
    second = supervisor.ticks_ms()

    assert second - first == 250


def test_ticks_ms_wraps_like_the_device(supervisor, monkeypatch) -> None:
    monkeypatch.setattr(
        supervisor.time, "monotonic", lambda: (supervisor.TICKS_PERIOD + 5) / 1000
    )

    assert supervisor.ticks_ms() == 5
