"""Screen-only policy features for the eight-card task."""

from dataclasses import dataclass

from PIL import Image, ImageChops

from core.action_chunk import Slice

CENTERS = tuple((130 + i % 4 * 180, 232 + i // 4 * 145) for i in range(8))


@dataclass(frozen=True)
class Scene:
    stage: int
    colors: tuple
    crosses: tuple

    @property
    def signature(self):
        return self.stage, self.colors, self.crosses

    def click(self, index):
        if type(index) is not int or not 0 <= index < len(CENTERS):
            raise ValueError("invalid tile")
        x, y = CENTERS[index]
        return Slice(0, "click", (round(x * 1000 / 799), round(y * 1000 / 499)))


def inspect_frame(image):
    if image.size != (800, 500) or image.getpixel((5, 5)) != (12, 29, 45):
        raise ValueError("unknown surface")
    bars = [image.getpixel((70 + 119 * i, 141)) for i in range(6)]
    stage = bars.count((91, 218, 189))
    if bars != [(91, 218, 189)] * stage + [(38, 72, 92)] * (6 - stage):
        raise ValueError("uncertain progress")
    colors = tuple(image.getpixel((x - 40, y + 30)) for x, y in CENTERS)
    crosses = tuple(
        all(
            image.getpixel((x + dx, y + dy)) == (255, 255, 255)
            for dx, dy in [(0, 14), (0, -14), (14, 0), (-14, 0)]
        )
        for x, y in CENTERS
    )
    if stage == 6 and colors[0] != (23, 68, 56):
        raise ValueError("missing finish panel")
    return Scene(stage, colors, crosses)


def changed_box(before: Image.Image, after: Image.Image):
    return ImageChops.difference(before, after).getbbox()
