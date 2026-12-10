import importlib
import sys
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest

from matrixbox_simulator.device.run_app import STUB_DIR

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLACK = (0, 0, 0)


@pytest.fixture(scope="module")
def stubs() -> Iterator[tuple[ModuleType, ModuleType]]:
    # The stubs import each other as top-level modules, just like on device.
    sys.path.insert(0, str(STUB_DIR))
    try:
        yield (
            importlib.import_module("displayio"),
            importlib.import_module("framebufferio"),
        )
    finally:
        sys.path.remove(str(STUB_DIR))


def make_red_green_grid(displayio: ModuleType, **kwargs: Any) -> Any:
    """A 2x1 bitmap: a red pixel, then a green one."""
    bitmap = displayio.Bitmap(2, 1, 3)
    bitmap[0, 0] = 1
    bitmap[1, 0] = 2

    palette = displayio.Palette(3)
    palette[0] = 0x000000
    palette[1] = 0xFF0000
    palette[2] = 0x00FF00

    return displayio.TileGrid(bitmap, pixel_shader=palette, **kwargs)


def render(
    framebufferio: ModuleType, node: Any, width: int, height: int
) -> list[tuple[int, ...]]:
    canvas = bytearray(width * height * 3)
    framebufferio._composite(node, canvas, width, height, 0, 0)

    return [tuple(canvas[i : i + 3]) for i in range(0, len(canvas), 3)]


def test_scale_two_draws_each_pixel_as_a_block(stubs) -> None:
    displayio, framebufferio = stubs
    group = displayio.Group(scale=2)
    group.append(make_red_green_grid(displayio))

    pixels = render(framebufferio, group, 4, 2)

    assert pixels == [RED, RED, GREEN, GREEN] * 2


def test_scale_multiplies_child_position(stubs) -> None:
    displayio, framebufferio = stubs
    group = displayio.Group(scale=2)
    group.append(make_red_green_grid(displayio, x=1))

    pixels = render(framebufferio, group, 6, 1)

    assert pixels == [BLACK, BLACK, RED, RED, GREEN, GREEN]


def test_nested_scales_compound(stubs) -> None:
    displayio, framebufferio = stubs
    outer = displayio.Group(scale=2)
    inner = displayio.Group(scale=2)
    inner.append(make_red_green_grid(displayio))
    outer.append(inner)

    pixels = render(framebufferio, outer, 8, 1)

    assert pixels == [RED] * 4 + [GREEN] * 4


def test_scaled_content_is_clipped_to_canvas(stubs) -> None:
    displayio, framebufferio = stubs
    group = displayio.Group(scale=3)
    group.append(make_red_green_grid(displayio, x=-1))

    pixels = render(framebufferio, group, 4, 1)

    assert pixels == [GREEN, GREEN, GREEN, BLACK]


def test_changing_scale_bumps_generation(stubs) -> None:
    displayio, _ = stubs
    group = displayio.Group()
    before = displayio.current_generation()

    group.scale = 1
    unchanged = displayio.current_generation()
    group.scale = 2

    assert unchanged == before
    assert displayio.current_generation() > before


def test_scale_below_one_is_rejected(stubs) -> None:
    displayio, _ = stubs

    with pytest.raises(ValueError):
        displayio.Group(scale=0)
