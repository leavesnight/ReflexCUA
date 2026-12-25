"""Pure pixel policy for the offline 960x640 layout, independent of its seed."""

from dataclasses import dataclass
from hashlib import sha256

from perception.roi import Region

OLD = Region(745, 285, 124, 48)
TOOLS = tuple(Region(316 + i * 140, 410, 124, 48) for i in range(3))
SIZE = (960, 640)
BLUE = (23, 92, 186)


@dataclass(frozen=True)
class Scene:
    state: str
    legacy: bool
    edits: tuple[int, ...]
    digest: str


def read_scene(view):
    im = view.image
    if im.size != SIZE:
        raise ValueError("layout changed")
    badges = view.observe_roi(Region(50, 552, 20, 28))
    color = badges.getpixel((6, 16))
    focus = im.getpixel((317, 302)) == (48, 103, 236)
    if im.getpixel((636, 300)) == (232, 133, 55):
        state = "panel"
    elif color == (8, 120, 87):
        state = "saved"
    elif color == (48, 103, 236) and focus:
        state = "focused"
    elif color == (100, 116, 139):
        state = "browse"
    else:
        state = "unknown"
    legacy = view.observe_roi(OLD).getpixel((10, 10)) == (226, 232, 254)
    edits = tuple(
        i
        for i, region in enumerate(TOOLS)
        if view.observe_roi(region).getpixel((10, 10)) == BLUE
    )
    return Scene(state, legacy, edits, sha256(im.tobytes()).hexdigest())
