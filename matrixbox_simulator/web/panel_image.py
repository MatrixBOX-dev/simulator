"""Draws a frame as the web renderer's panel view, glowing round LEDs in a
dark housing on a transparent background, with Pillow alone so no browser
is needed. Mirrors the browser's canvas renderer step for step, so keep the
two in sync by hand.
"""

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# Same values as the browser renderer's LED look.
LIT_THRESHOLD = 24
GLOW_RADIUS_PER_LED = 0.7
GLOW_STRENGTH = 0.55
DOT_RADIUS_PER_LED = 0.36
FACE_COLOR = (7, 7, 9)
UNLIT_DOT_COLOR = (20, 20, 23)
HOUSING_COLOR = (26, 26, 30)
PANEL_HOUSING_LEDS = 3
HOUSING_CORNER_LEDS = 2

# Pillow draws shapes without antialiasing, so they're drawn this many
# times larger and scaled down to get the canvas's smooth edges.
SUPERSAMPLE = 4


class PanelImage:
    def __init__(self, width: int, height: int, led_size: int) -> None:
        self.width = width
        self.height = height
        self.led_size = max(2, led_size)

    def render(self, rgb: bytes) -> Image.Image:
        size = self.led_size
        face_offset = PANEL_HOUSING_LEDS * size
        face_size = (self.width * size, self.height * size)
        dot_mask = self._dot_mask()

        face = Image.new("RGB", face_size, FACE_COLOR)
        face.paste(UNLIT_DOT_COLOR, (0, 0, *face_size), dot_mask)

        lit = self._lit_dots(rgb, dot_mask)
        # CSS blur() and Pillow's GaussianBlur both take the standard
        # deviation, so the glow spreads the same distance as in the browser.
        glow = lit.filter(ImageFilter.GaussianBlur(size * GLOW_RADIUS_PER_LED))
        glow = glow.point(lambda value: round(value * GLOW_STRENGTH))
        face = ImageChops.add(face, glow)
        face = ImageChops.lighter(face, lit)

        image = self._housing()
        image.paste(face, (face_offset, face_offset))

        return image

    def _housing(self) -> Image.Image:
        size = self.led_size
        padding = PANEL_HOUSING_LEDS * 2
        image_size = ((self.width + padding) * size, (self.height + padding) * size)
        large_size = (image_size[0] * SUPERSAMPLE, image_size[1] * SUPERSAMPLE)

        large_mask = Image.new("L", large_size, 0)
        ImageDraw.Draw(large_mask).rounded_rectangle(
            (0, 0, large_size[0] - 1, large_size[1] - 1),
            radius=HOUSING_CORNER_LEDS * size * SUPERSAMPLE,
            fill=255,
        )
        mask = large_mask.resize(image_size, Image.Resampling.BOX)

        image = Image.new("RGBA", image_size, (*HOUSING_COLOR, 0))
        image.putalpha(mask)

        return image

    def _dot_mask(self) -> Image.Image:
        size = self.led_size
        large = size * SUPERSAMPLE
        radius = large * DOT_RADIUS_PER_LED
        center = large / 2

        large_dot = Image.new("L", (large, large), 0)
        ImageDraw.Draw(large_dot).ellipse(
            (center - radius, center - radius, center + radius, center + radius),
            fill=255,
        )
        dot = large_dot.resize((size, size), Image.Resampling.BOX)

        mask = Image.new("L", (self.width * size, self.height * size), 0)
        for y in range(self.height):
            for x in range(self.width):
                mask.paste(dot, (x * size, y * size))

        return mask

    def _lit_dots(self, rgb: bytes, dot_mask: Image.Image) -> Image.Image:
        pixels = bytearray(rgb)
        # Near-black is left fully dark, so faint noise doesn't light up
        # dots a real panel would show as off.
        for offset in range(0, len(pixels), 3):
            if (
                pixels[offset] + pixels[offset + 1] + pixels[offset + 2]
                <= LIT_THRESHOLD
            ):
                pixels[offset : offset + 3] = b"\x00\x00\x00"

        frame = Image.frombytes("RGB", (self.width, self.height), bytes(pixels))
        scaled = frame.resize(dot_mask.size, Image.Resampling.NEAREST)
        black = Image.new("RGB", dot_mask.size, (0, 0, 0))

        return Image.composite(scaled, black, dot_mask)
