import importlib
import sys
from collections.abc import Iterator
from types import ModuleType

import pytest

from matrixbox_simulator.device.run_app import STUB_DIR


@pytest.fixture(scope="module")
def displayio() -> Iterator[ModuleType]:
    # The stubs import each other as top-level modules, just like on device.
    sys.path.insert(0, str(STUB_DIR))
    try:
        yield importlib.import_module("displayio")
    finally:
        sys.path.remove(str(STUB_DIR))


def test_int_index_is_row_major(displayio) -> None:
    bitmap = displayio.Bitmap(3, 2, 8)

    bitmap[4] = 7

    assert bitmap[1, 1] == 7
    assert bitmap[4] == 7


def test_tuple_index_still_works(displayio) -> None:
    bitmap = displayio.Bitmap(3, 2, 8)

    bitmap[2, 1] = 5

    assert bitmap[5] == 5


@pytest.mark.parametrize("key", [6, -1, (3, 0), (0, 2), (-1, 0)])
def test_out_of_bounds_raises(displayio, key) -> None:
    bitmap = displayio.Bitmap(3, 2, 8)

    with pytest.raises(IndexError):
        bitmap[key] = 1
