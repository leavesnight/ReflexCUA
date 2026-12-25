"""Read-only pixel observations. Coordinates refer to the unscaled capture."""

from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageChops

from core.action_chunk import pixel


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    w: int
    h: int

    def bounds(self, size):
        if (
            not all(type(v) is int for v in (self.x, self.y, self.w, self.h))
            or min(self.w, self.h) < 1
            or min(self.x, self.y) < 0
            or self.x + self.w > size[0]
            or self.y + self.h > size[1]
        ):
            raise ValueError("ROI outside source")
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    def project(self, u, v, size):
        self.bounds(size)
        x = self.x + pixel(u, self.w)
        y = self.y + pixel(v, self.h)
        return tuple(
            1000 * p / max(1, d - 1) for p, d in zip((x, y), size, strict=True)
        )


class Vision:
    def __init__(self, png, frame_id, log=None):
        with Image.open(BytesIO(png)) as raw:
            self.image = raw.convert("RGB")
        self.frame_id, self.log = frame_id, log

    def _record(self, kind, image):
        if self.log is not None:
            self.log.emit(
                "observation",
                method=kind,
                frame_id=self.frame_id,
                pixels=image.width * image.height,
            )
        return image

    def observe_full(self, limit=None):
        image = self.image.copy()
        if limit is not None:
            image.thumbnail(limit)
        return self._record("full", image)

    def observe_roi(self, region):
        return self._record("roi", self.image.crop(region.bounds(self.image.size)))

    def observe_diff(self, previous, *, ignore=(), threshold=10):
        if self.image.size != previous.image.size:
            raise ValueError("capture size changed")
        if not 0 <= threshold <= 255:
            raise ValueError("invalid threshold")
        diff = ImageChops.difference(self.image, previous.image)
        for region in ignore:
            diff.paste((0, 0, 0), region.bounds(self.image.size))
        diff = diff.point(lambda p: 255 if p > threshold else 0)
        self._record("diff", diff)
        return diff.getbbox()
