"""Screen checks for one factory viewport and its Principled BSDF base color."""

import json
from pathlib import Path
from statistics import median

from PIL import Image

from recorder.evidence import asset, require
from tasks.blender.verify import outline

CENTER = (512, 375)
TAB = (1074, 719)
PREVIEW = (998, 40)
SWATCH = (1205, 657)
RED = (1134, 505)
BLUE = (1195, 399)
AWAY = (853, 391)
APPROVED = frozenset((CENTER, TAB, PREVIEW, SWATCH, RED, BLUE, AWAY))


def wheel(image):
    a, b, c = (image.getpixel(p) for p in ((1134, 374), (1070, 408), (1190, 471)))
    return (
        a[0] < 100
        and min(a[1:]) > 185
        and b[1] > 185
        and max(b[0], b[2]) < 100
        and min(c[0], c[2]) > 170
        and c[1] < 100
    )


def preview(image):
    region = image.crop((989, 32, 1006, 49))
    return (
        sum(
            n
            for n, (r, g, b) in region.getcolors(300)
            if b > 148 and b - r > 70 and b - g > 38
        )
        >= 40
    )


def cube(image):
    box = outline(image)
    if not box:
        return False
    x, y, w, h = box
    return (
        abs(x + w / 2 - 529) < 6
        and abs(y + h / 2 - 388) < 6
        and abs(w - h) < 5
        and 75 <= w <= 335
    )


def classify(rgb):
    r, g, b = rgb
    if min(rgb) > 90 and max(rgb) - min(rgb) < 30:
        return "neutral"
    if r > 130 and r - max(g, b) > 75:
        return "red"
    if b > 130 and b - max(r, g) > 75:
        return "blue"
    return "unknown"


def state(im):
    # Four samples clear of the crosshair, selection edges, axes and cursor.
    centers = ((509, 366), (550, 366), (509, 408), (550, 408))
    readings = [im.getpixel(pos) for pos in centers]
    face = [int(median(c)) for c in zip(*readings, strict=True)]
    chip = list(im.getpixel((1218, 660)))
    colors = {classify(c) for c in readings}
    color = classify(chip)
    return {
        "color": color if colors == {color} else "unknown",
        "face_rgb": face,
        "swatch_rgb": chip,
        "wheel": wheel(im),
        "preview": preview(im),
        "box": outline(im),
        "selected": cube(im),
    }


def click_allowed(image, px):
    if image.size != (1280, 800) or not cube(image):
        return False
    if px == TAB:
        icon = image.getpixel((1075, 712))
        return not wheel(image) and icon[0] - icon[1] > 38
    if px == PREVIEW:
        return (
            not preview(image)
            and not wheel(image)
            and classify(image.getpixel((1218, 660))) == "neutral"
        )
    if px == SWATCH:
        return (
            preview(image)
            and not wheel(image)
            and classify(image.getpixel((1218, 660))) == "neutral"
        )
    return px in (RED, BLUE) and preview(image) and wheel(image)


def measure(root, case, rows):
    require(case in ("before", "after"), "unsupported correction point")

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    marks = of("material_check")
    require(
        [m["name"] for m in marks] == ["ready", "requested", "resumed", "finished"],
        "checkpoints",
    )
    observed = {}
    original = "red" if case == "after" else "neutral"
    frames = {r["frame_id"]: r for r in of("frame")}
    for m, expected, plan in zip(
        marks, ["neutral", original, original, "blue"], [1, 1, 2, 2], strict=True
    ):
        frame = frames.get(m["frame_id"])
        require(
            frame
            and frame["plan_id"] == m["plan_id"] == plan
            and frame["seq"] < m["seq"]
            and not any(
                row["type"] in ("frame", "dispatch", "interrupt")
                for row in rows[frame["seq"] : m["seq"] - 1]
            ),
            "stale material evidence",
        )
        with Image.open(asset(root, frame["path"])) as png:
            actual = state(png.convert("RGB"))
        require(
            actual["selected"]
            and actual["preview"]
            and actual["color"] == expected
            and actual["box"][2] >= 170
            and all(
                m.get(key) == actual[key]
                for key in (
                    "color",
                    "face_rgb",
                    "swatch_rgb",
                    "wheel",
                    "preview",
                    "selected",
                )
            )
            and tuple(m["box"]) == actual["box"]
            and actual["wheel"] == (m["name"] in ("requested", "resumed")),
            "material evidence differs",
        )
        observed[m["name"]] = actual
    clicks = [
        (r["plan_id"], tuple(r["pixel_xy"]))
        for r in of("dispatch")
        if r["op"] == "click"
    ]
    expected = [(1, TAB), (1, PREVIEW), (1, SWATCH)]
    if case == "after":
        expected.append((1, RED))
    require(clicks == expected + [(2, BLUE)], "color dispatch count")
    for action in of("dispatch"):
        if action["op"] != "click":
            continue
        frame = frames.get(action["frame_id"])
        require(
            frame
            and frame["plan_id"] == action["plan_id"]
            and frame["seq"] < action["seq"]
            and not any(
                row["type"] in ("frame", "dispatch", "interrupt")
                for row in rows[frame["seq"] : action["seq"] - 1]
            ),
            "stale material target",
        )
        with Image.open(asset(root, frame["path"])) as png:
            require(
                click_allowed(png.convert("RGB"), tuple(action["pixel_xy"])),
                "unconfirmed material target",
            )
    require(
        [r["value"] for r in of("dispatch") if r["op"] == "hotkey"]
        == ["Escape", "KP_1"] + ["KP_Add"] * 5
        and all(
            r["op"] == "hotkey"
            or (r["op"] in ("click", "move") and tuple(r["pixel_xy"]) in APPROVED)
            for r in of("dispatch")
        ),
        "unapproved input",
    )
    require(
        len(of("speech")) == 1
        and of("speech")[0]["intent"] == "correction"
        and of("speech")[0]["speaker"] == "user"
        and of("speech")[0]["final"] is True
        and len(of("interrupt"))
        == len(of("stopped"))
        == len(of("resume"))
        == len(of("rejected"))
        == 1
        and of("rejected")[0]["plan_id"] == 1
        and [(r["phase"], r["released"]) for r in of("release_check")]
        == [("stopped", True), ("finished", True)],
        "missing interruption or release",
    )
    stop = of("stopped")[0]
    trigger = of("speech")[0]
    if of("speech_hold"):
        (trigger,) = of("speech_hold")
        (activity,) = of("speech_activity")
        (transcript,) = of("transcript")
        require(
            activity["seq"] < trigger["seq"]
            and trigger["turn"] == transcript["turn"] == of("speech")[0]["turn"]
            and stop["seq"]
            < transcript["seq"]
            < of("speech")[0]["seq"]
            < of("release_check")[0]["seq"],
            "unconfirmed speech correction",
        )
    require(
        marks[1]["seq"]
        < trigger["seq"]
        < of("interrupt")[0]["seq"]
        < stop["seq"]
        < of("release_check")[0]["seq"]
        < of("resume")[0]["seq"]
        < of("rejected")[0]["seq"]
        < frames[marks[2]["frame_id"]]["seq"]
        < marks[2]["seq"]
        < next(
            r["seq"] for r in of("dispatch") if r["op"] == "click" and r["plan_id"] == 2
        )
        < frames[marks[3]["frame_id"]]["seq"]
        < marks[3]["seq"]
        < of("release_check")[1]["seq"]
        and not any(
            r["plan_id"] == 1 and r["seq"] > of("interrupt")[0]["seq"]
            for r in of("dispatch")
        ),
        "stale dispatch",
    )
    cancelled = [r for r in of("chunk_end") if r["stop_reason"] == "interrupt"]
    require(
        len(cancelled) == int(case == "before")
        and all(r["executed_count"] == 0 for r in cancelled),
        "queued click",
    )
    if cancelled:
        from adapters.base import point

        prediction = next(
            r for r in of("prediction") if r["chunk_id"] == cancelled[0]["chunk_id"]
        )
        (action,) = prediction["slices"]
        require(
            marks[1]["seq"] < prediction["seq"] < trigger["seq"]
            and action["op"] == "click"
            and point(action["value"], (1280, 800)) == RED,
            "expected pending red click",
        )
    return {
        "passed": True,
        "task_success": True,
        "case": case,
        "evidence": observed,
        "stale_dispatches": 0,
        "red_clicks": int(case == "after"),
        "blue_clicks": 1,
        "stop_ms": round(stop["stopped_ms"] - stop["received_ms"], 3),
    }


def verify(root, case):
    from core.action_chunk import MATERIAL
    from recorder.evidence import check_events

    root = Path(root)
    rows = [
        json.loads(line)
        for line in asset(root, "events.jsonl").read_text("utf8").splitlines()
    ]
    check_events(rows, MATERIAL, root, (1280, 800))
    require(asset(root, "screen.mp4").stat().st_size > 0, "empty recording")
    result = measure(root, case, rows)
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result
