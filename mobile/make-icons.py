"""Create Windows-buildable PNG icons and iPhone 14 Pro Max launch images."""

from pathlib import Path

from PIL import Image, ImageDraw

PUBLIC = Path(__file__).resolve().parent / "public"
BLUE, BACKGROUND, INK = "#3b82f6", "#0b0f17", "#081525"


def mark(size, *, rounded):
    image = Image.new("RGB", (size, size), BACKGROUND if rounded else BLUE)
    draw = ImageDraw.Draw(image)
    if rounded:
        draw.rounded_rectangle((0, 0, size - 1, size - 1), size // 4, fill=BLUE)
    outline = [(30, 71), (30, 29), (39, 29), (61, 57), (61, 29), (70, 29), (70, 71),
               (61, 71), (39, 43), (39, 71)]
    draw.polygon([(round(x * size / 100), round(y * size / 100)) for x, y in outline], fill=INK)
    return image


if __name__ == "__main__":
    for name, size in (("icon-192", 192), ("icon-512", 512), ("apple-touch-icon", 180)):
        mark(size, rounded=False).save(PUBLIC / f"{name}.png", optimize=True)
    for name, shape in (("portrait", (1290, 2796)), ("landscape", (2796, 1290))):
        screen = Image.new("RGB", shape, BACKGROUND)
        screen.paste(mark(192, rounded=True), ((shape[0] - 192) // 2, (shape[1] - 192) // 2))
        screen.save(PUBLIC / f"launch-{name}.png", optimize=True)
