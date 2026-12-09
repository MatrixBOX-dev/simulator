from pathlib import Path

import pytest
from PIL import Image, ImageChops

from matrixbox_simulator.term import wire
from matrixbox_simulator.web.capture import WebCapture
from matrixbox_simulator.web.panel_image import (
    FACE_COLOR,
    HOUSING_COLOR,
    PANEL_HOUSING_LEDS,
    UNLIT_DOT_COLOR,
    PanelImage,
)

LED_SIZE = 8
LIT_COLOR = (255, 160, 32)


def frame_with_lit_pixels(
    width: int, height: int, lit: list[tuple[int, int]], color: tuple[int, int, int]
) -> bytes:
    pixels = bytearray(width * height * 3)
    for x, y in lit:
        offset = (y * width + x) * 3
        pixels[offset : offset + 3] = bytes(color)

    return bytes(pixels)


def led_center(x: int, y: int) -> tuple[int, int]:
    face_offset = PANEL_HOUSING_LEDS * LED_SIZE

    return (
        face_offset + x * LED_SIZE + LED_SIZE // 2,
        face_offset + y * LED_SIZE + LED_SIZE // 2,
    )


def render(lit: list[tuple[int, int]], color: tuple[int, int, int] = LIT_COLOR):
    rgb = frame_with_lit_pixels(16, 8, lit, color)

    return PanelImage(16, 8, LED_SIZE).render(rgb)


def test_image_is_the_face_plus_a_housing_on_every_side() -> None:
    image = render([])

    assert image.mode == "RGBA"
    assert image.size == ((16 + 6) * LED_SIZE, (8 + 6) * LED_SIZE)


def test_rounded_corners_are_transparent_and_edges_are_housing() -> None:
    image = render([])
    width, height = image.size

    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((width - 1, height - 1))[3] == 0
    assert image.getpixel((width // 2, 1)) == (*HOUSING_COLOR, 255)


def test_dark_panel_shows_unlit_dots_on_the_face() -> None:
    image = render([])
    center_x, center_y = led_center(3, 3)

    assert image.getpixel((center_x, center_y)) == (*UNLIT_DOT_COLOR, 255)
    gap = (center_x + LED_SIZE // 2, center_y + LED_SIZE // 2)
    assert image.getpixel(gap) == (*FACE_COLOR, 255)


def test_lit_dot_shows_its_color_and_glows_into_the_gap() -> None:
    image = render([(3, 3)])
    center_x, center_y = led_center(3, 3)

    red, green, blue, _alpha = image.getpixel((center_x, center_y))
    assert red == 255
    assert green >= LIT_COLOR[1]
    assert blue >= LIT_COLOR[2]

    gap_red = image.getpixel((center_x + LED_SIZE // 2, center_y))[0]
    assert gap_red > FACE_COLOR[0] + 5


def test_near_black_pixels_stay_dark() -> None:
    image = render([(3, 3)], color=(8, 8, 8))

    assert image.getpixel(led_center(3, 3)) == (*UNLIT_DOT_COLOR, 255)


def test_matches_the_browser_panel_view(tmp_path: Path) -> None:
    lit = [(x, 4) for x in range(16)] + [(5, 1), (12, 6)]
    rgb = frame_with_lit_pixels(16, 8, lit, LIT_COLOR)
    output = tmp_path / "browser.png"
    frame = wire.Frame(width=16, height=8, pixels=rgb)
    try:
        WebCapture(frame, "panel", led_size=LED_SIZE).save(output)
    except SystemExit as exit_error:
        pytest.skip(f"no headless browser available: {exit_error}")

    browser = Image.open(output).convert("RGBA")
    pillow = PanelImage(16, 8, LED_SIZE).render(rgb)
    assert browser.size == pillow.size

    difference = ImageChops.difference(browser, pillow).convert("L")
    histogram = difference.histogram()
    total = sum(histogram)
    mean_difference = (
        sum(value * count for value, count in enumerate(histogram)) / total
    )
    assert mean_difference < 5
