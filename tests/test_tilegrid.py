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


def make_sprite_sheet(displayio: ModuleType) -> tuple[object, object]:
    """Two 2x2 tiles side by side: tile 0 solid red, tile 1 solid green."""
    bitmap = displayio.Bitmap(4, 2, 3)
    for y in range(2):
        for x in range(4):
            bitmap[x, y] = 1 if x < 2 else 2

    palette = displayio.Palette(3)
    palette[0] = 0x000000
    palette[1] = 0xFF0000
    palette[2] = 0x00FF00

    return bitmap, palette


def render(
    framebufferio: ModuleType, node: Any, width: int, height: int
) -> list[tuple[int, ...]]:
    canvas = bytearray(width * height * 3)
    framebufferio._composite(node, canvas, width, height, node.x, node.y)

    return [tuple(canvas[i : i + 3]) for i in range(0, len(canvas), 3)]


def test_untiled_grid_draws_whole_bitmap(stubs) -> None:
    displayio, framebufferio = stubs
    bitmap, palette = make_sprite_sheet(displayio)
    grid = displayio.TileGrid(bitmap, pixel_shader=palette)

    pixels = render(framebufferio, grid, 4, 2)

    assert pixels == [RED, RED, GREEN, GREEN] * 2


def test_item_assignment_selects_tile(stubs) -> None:
    displayio, framebufferio = stubs
    bitmap, palette = make_sprite_sheet(displayio)
    grid = displayio.TileGrid(bitmap, pixel_shader=palette, tile_width=2, tile_height=2)

    assert render(framebufferio, grid, 4, 2) == [RED, RED, BLACK, BLACK] * 2

    grid[0] = 1

    assert grid[0] == 1
    assert render(framebufferio, grid, 4, 2) == [GREEN, GREEN, BLACK, BLACK] * 2


def test_multi_cell_grid_uses_default_tile_and_tuple_index(stubs) -> None:
    displayio, framebufferio = stubs
    bitmap, palette = make_sprite_sheet(displayio)
    grid = displayio.TileGrid(
        bitmap,
        pixel_shader=palette,
        width=2,
        height=1,
        tile_width=2,
        tile_height=2,
        default_tile=1,
    )
    grid[1, 0] = 0

    assert grid[0] == 1
    assert render(framebufferio, grid, 4, 2) == [GREEN, GREEN, RED, RED] * 2


def test_tile_assignment_bumps_generation_only_on_change(stubs) -> None:
    displayio, _ = stubs
    bitmap, palette = make_sprite_sheet(displayio)
    grid = displayio.TileGrid(bitmap, pixel_shader=palette, tile_width=2, tile_height=2)

    before = displayio.current_generation()
    grid[0] = 0
    assert displayio.current_generation() == before

    grid[0] = 1
    assert displayio.current_generation() == before + 1


def test_out_of_bounds_index_and_tile_raise(stubs) -> None:
    displayio, _ = stubs
    bitmap, palette = make_sprite_sheet(displayio)
    grid = displayio.TileGrid(bitmap, pixel_shader=palette, tile_width=2, tile_height=2)

    with pytest.raises(IndexError):
        grid[1] = 0

    with pytest.raises(ValueError):
        grid[0] = 2
