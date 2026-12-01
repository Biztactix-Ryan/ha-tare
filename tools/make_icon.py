"""Draws Tare's icon: a scale seen from above, its display reading zero. Run to regenerate brand/*.png."""

from pathlib import Path

from PIL import Image, ImageDraw

BODY, BODY_EDGE = (15, 118, 110), (13, 94, 88)  # teal
SCREEN, DIGIT, PAD = (6, 40, 38), (153, 246, 228), (45, 160, 150)
OUT = Path(__file__).resolve().parents[1] / "custom_components" / "tare" / "brand"


def draw(size: int) -> Image.Image:
    s = size * 4  # draw large, shrink for smooth edges
    u = s / 256
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)

    def box(x0, y0, x1, y1, radius, fill):
        d.rounded_rectangle([x0 * u, y0 * u, x1 * u, y1 * u], radius=radius * u, fill=fill)

    box(16, 16, 240, 240, 52, BODY_EDGE)
    box(22, 22, 234, 234, 47, BODY)
    # The display, reading 0.0: that is what taring a scale does.
    box(62, 44, 194, 108, 18, SCREEN)
    for x in (82, 142):  # two zeros
        box(x, 56, x + 32, 96, 13, DIGIT)
        box(x + 9, 65, x + 23, 87, 6, SCREEN)
    box(123, 86, 133, 96, 5, DIGIT)  # the decimal point
    # The two foot plates.
    box(48, 132, 114, 212, 22, PAD)
    box(142, 132, 208, 212, 22, PAD)
    return image.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        draw(size).save(OUT / name, optimize=True)
        print(OUT / name)
