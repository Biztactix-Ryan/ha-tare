"""Render a person's name the way the scale wants it: a 1-bit picture, 104x32, row by row, most significant
bit first, 1 = ink. The scale has no font of its own for names. Blocking (Pillow): call from an executor."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from .protocol import NAME_BITMAP_BYTES, NAME_CANVAS


def render_name(text: str) -> bytes:
    width, height = NAME_CANVAS
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    text = text.strip()
    if text:
        size = height
        while True:
            font = ImageFont.load_default(size=size)  # Pillow's bundled scalable font; no system fonts needed
            left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
            if (right - left <= width - 2 and bottom - top <= height - 2) or size <= 8:
                break
            size -= 1
        draw.text(((width - (right - left)) // 2 - left, (height - (bottom - top)) // 2 - top), text,
                  font=font, fill=0)
    bits = [1 if pixel < 128 else 0 for pixel in image.tobytes()]
    packed = bytes(
        sum(bit << (7 - i) for i, bit in enumerate(bits[offset : offset + 8])) for offset in range(0, len(bits), 8)
    )
    return packed.ljust(NAME_BITMAP_BYTES, b"\0")
