"""Blender 5.2 factory layout at 150% Windows scale. Validate three projections."""

import json

from PIL import Image

from adapters.base import point
from core.action_chunk import POINTER
from recorder.evidence import asset, check_events, require
from tasks.blender.verify import outline

SIZE = (1280, 800)
DISMISS = (162, 371)
TOP = (973, 147)
SCALE = (43, 358)
SELECT = (43, 150)
FRONT = (973, 238)
SIDE = (1021, 190)
DRAG = tuple((x, 374) for x in (645, 646, 653, 667, 687, 715, 741, 761))


def tint(rgb):
    r, g, b = rgb
    if r > 158 and r - max(g, b) > 78:
        return "r"
    if g > 135 and g - r > 38 and g - b > 65:
        return "g"
    if b > 145 and b - r > 68 and b - g > 38:
        return "b"
    return "-"


def splash(im):
    return (
        im.size == SIZE
        and im.getpixel((345, 530)) == (24, 24, 24)
        and im.getpixel((520, 695)) == (84, 84, 84)
        and tint(im.getpixel((20, 149))) == "b"
        and im.resize((64, 40)).getcolors(128) is None
    )


def state(im):
    label = "".join(tint(im.getpixel(p)) for p in ((965, 187), (1015, 185), (965, 135)))
    view = {"brg": "top", "grb": "front", "rgb": "side"}.get(label, "unknown")
    box = outline(im)
    if (
        view == "unknown"
        and box
        and abs(box[2] - 109) <= 3
        and abs(box[3] - 117) <= 3
        and tint(im.getpixel((967, 137))) == "b"
    ):
        view = "perspective"
    scale = tint(im.getpixel((20, 349))) == "b"
    selected = tint(im.getpixel((20, 149))) == "b"
    return {
        "view": view,
        "scale": scale,
        "handle": tint(im.getpixel((644, 372))) == "r",
        "select": selected,
        "box": box,
    }


def ready(im):
    s = state(im)
    return s["view"] == "top" and s["scale"] and s["handle"]


def handle_width(im):
    """Sample the selected edges above and below the gizmo's X-axis."""
    if not ready(im):
        return None
    widths = []
    for y in (346, 355, 389, 400):
        edges = []
        for x in range(320, 735):
            r, g, b = im.getpixel((x, y))
            if r > 192 and 82 < g < 216 and b < 143:
                edges.append(x)
        if not 2 <= len(edges) <= 8 or abs(edges[0] + edges[-1] - 1053) > 6:
            return None
        widths.append(edges[-1] - edges[0] + 1)
    return widths[0] if len(set(widths)) == 1 else None


def projection(s, view, *, long=False):
    if s["view"] != view or not s["select"] or s["scale"] or not s["box"]:
        return False
    x, y, w, h = s["box"]
    return (
        abs(x + w / 2 - 527) < 4
        and abs(y + h / 2 - 375) < 4
        and 78 <= h <= 84
        and ((135 <= w <= 166) if long else (78 <= w <= 84))
    )


def allowed(im, xy):
    if im.size != SIZE:
        return False
    if xy == DISMISS:
        return splash(im)
    s = state(im)
    return (
        (xy == TOP and s["view"] == "perspective" and s["select"])
        or (xy == SCALE and projection(s, "top"))
        or (xy == SELECT and ready(im))
        or (xy == FRONT and projection(s, "top", long=True))
        or (xy == SIDE and projection(s, "front", long=True))
    )


def measure(root, rows):
    def of(kind):
        return [r for r in rows if r["type"] == kind]

    marks = of("projection")
    require(
        [m["name"] for m in marks] == ["initial", "stretched", "front", "side"],
        "missing projections",
    )
    frames = {f["frame_id"]: f for f in of("frame")}
    boxes = {}
    for m, view, long, plan in zip(
        marks,
        ("top", "top", "front", "side"),
        (False, True, True, False),
        (1, 2, 2, 2),
        strict=True,
    ):
        f = frames[m["frame_id"]]
        require(
            f["plan_id"] == m["plan_id"] == plan
            and f["seq"] < m["seq"]
            and not any(
                r["type"] in ("frame", "dispatch", "interrupt")
                for r in rows[f["seq"] : m["seq"] - 1]
            ),
            "stale projection",
        )
        with Image.open(asset(root, f["path"])) as im:
            measured = state(im.convert("RGB"))
        require(
            projection(measured, view, long=long)
            and measured["box"] == tuple(m["box"])
            and m["view"] == view,
            "invalid projection",
        )
        boxes[m["name"]] = measured["box"]
    w, h = boxes["stretched"][2:]
    require(
        abs(w - boxes["front"][2]) <= 2
        and abs(boxes["initial"][2] - boxes["side"][2]) <= 2
        and max(abs(b[3] - h) for b in boxes.values()) <= 2,
        "projection mismatch",
    )
    expected = [
        ("move", DRAG[0]),
        ("down", "left"),
        *(("move", xy) for xy in DRAG[1:]),
        ("up", "left"),
    ]
    clicks = (
        [(1, "click", xy) for xy in (DISMISS, TOP, SCALE)]
        + [(1, k, v) for k, v in expected]
        + [(2, "click", xy) for xy in (SELECT, FRONT, SIDE)]
    )
    actual = [
        (
            r["plan_id"],
            r["op"],
            tuple(r["pixel_xy"]) if r["op"] in ("move", "click") else r["value"],
        )
        for r in of("dispatch")
    ]
    require(actual == clicks, "unverified stretch path or stale input")
    dispatches = of("dispatch")
    for event in dispatches:
        if event["op"] == "click" or event is dispatches[3]:
            with Image.open(asset(root, frames[event["frame_id"]]["path"])) as im:
                picture = im.convert("RGB")
            require(
                allowed(picture, tuple(event["pixel_xy"]))
                if event["op"] == "click"
                else ready(picture),
                "unverified control",
            )
    require(
        all(
            r["chunk_id"] == dispatches[3]["chunk_id"]
            for r in dispatches[3 : 3 + len(expected)]
        ),
        "incomplete gesture",
    )
    for m, start, end in zip(marks, (1, -3, -2, -1), (2, -2, -1, None), strict=True):
        require(
            dispatches[start]["seq"] < frames[m["frame_id"]]["seq"]
            and (end is None or m["seq"] < dispatches[end]["seq"]),
            "projection not tied to click",
        )
    abort = [c for c in of("chunk_end") if c["stop_reason"] == "interrupt"]
    require(
        len(abort) == 1
        and abort[0]["executed_count"] == 0
        and abort[0]["cancelled_from"] == 0,
        "repeat not cancelled",
    )
    queued = next(r for r in of("prediction") if r["chunk_id"] == abort[0]["chunk_id"])
    for planned, width in ((dispatches[3], boxes["initial"][2]), (queued, w)):
        with Image.open(asset(root, frames[planned["frame_id"]]["path"])) as im:
            measured_width = handle_width(im.convert("RGB"))
        require(
            measured_width is not None and abs(measured_width - width) <= 2,
            "shape at drag boundary",
        )
    require(
        [
            (s["op"], point(s["value"], SIZE) if s["op"] == "move" else s["value"])
            for s in queued["slices"]
        ]
        == expected,
        "unexpected repeat",
    )
    require(
        len(of("speech"))
        == len(of("interrupt"))
        == len(of("stopped"))
        == len(of("release_check"))
        == len(of("resume"))
        == len(of("rejected"))
        == 1
        and of("speech")[0]["intent"] == "pause"
        and of("rejected")[0]["plan_id"] == 1
        and of("release_check")[0]["adapter_up"] is True,
        "stop or handback",
    )
    receipt = of("stopped")[0]
    require(
        marks[0]["seq"]
        < of("dispatch")[3]["seq"]
        < queued["seq"]
        < of("interrupt")[0]["seq"]
        < receipt["seq"]
        < of("resume")[0]["seq"]
        < of("rejected")[0]["seq"]
        < marks[1]["seq"]
        < marks[2]["seq"]
        < marks[3]["seq"],
        "projection order",
    )
    return {
        "passed": True,
        "task_success": True,
        "case": "stretch",
        "boxes": boxes,
        "stale_dispatches": 0,
        "drag_count": 1,
        "cancelled_slices": len(expected),
        "stop_ms": round(receipt["stopped_ms"] - receipt["received_ms"], 3),
    }


def verify(root):
    rows = [
        json.loads(line)
        for line in asset(root, "events.jsonl").read_text("utf8").splitlines()
    ]
    check_events(rows, POINTER, root, SIZE)
    require(asset(root, "screen.mp4").stat().st_size > 0, "empty recording")
    result = measure(root, rows)
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result
