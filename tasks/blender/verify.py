"""Pixel evidence for the factory cube in Blender 3.6 at 1280 x 800."""

import json

from PIL import Image, ImageChops

ROI = (310, 185, 755, 595)


def outline(image):
    """Measure orange selection edges only inside the viewport, away from other panels."""
    red, green, blue = image.crop(ROI).split()
    mask = ImageChops.multiply(
        red.point(lambda x: 255 if x > 192 else 0),
        green.point(lambda x: 255 if 82 < x < 216 else 0),
    )
    mask = ImageChops.multiply(mask, blue.point(lambda x: 255 if x < 143 else 0))
    box = mask.getbbox()
    if not box:
        return None
    x, y, r, b = box
    return (x + ROI[0], y + ROI[1], r - x, b - y)


def diff(a, b, box):
    im = ImageChops.difference(a.crop(box), b.crop(box)).convert("L")
    hist = im.histogram()
    return sum(hist[23:])


def front(image):
    box = outline(image)
    if box is None:
        return False
    x, y, w, h = box
    return (
        abs(x + w / 2 - 529) < 4
        and abs(y + h / 2 - 388) < 4
        and 76 <= w <= 88
        and abs(w - h) < 3
    )


def measure(screens):
    first, orbit, restored, scaled, undone = (
        screens[k] for k in ("front", "orbit", "restored", "scaled", "undone")
    )
    boxes = {k: outline(v) for k, v in screens.items()}
    unexpected = [k for k in ("front", "restored", "undone") if not front(screens[k])]
    if unexpected or not boxes["scaled"]:
        raise ValueError("required orange cube silhouette absent")
    ratio = [boxes["scaled"][i] / boxes["restored"][i] for i in (2, 3)]
    orbit_delta = diff(first, orbit, ROI)
    recovery_delta = diff(first, restored, ROI)
    undo_delta = diff(restored, undone, ROI)
    fields = [(1170, 569 + 21 * i, 1216, 585 + 21 * i) for i in range(3)]
    scale_pixels = [diff(restored, scaled, f) for f in fields]
    undo_pixels = [diff(restored, undone, f) for f in fields]
    return {
        "boxes_xywh": boxes,
        "ratio": ratio,
        "orbit_changed_px": orbit_delta,
        "restored_changed_px": recovery_delta,
        "undo_changed_px": undo_delta,
        "scale_fields_delta": scale_pixels,
        "undo_fields_delta": undo_pixels,
        "verified": boxes["orbit"] is not None
        and max(boxes["orbit"][2:]) > 94
        and orbit_delta > 1200
        and max(recovery_delta, undo_delta) < 400
        and all(1.91 < r < 2.09 for r in ratio)
        and min(scale_pixels) > 12
        and max(undo_pixels) < 8,
    }


def verify(root):
    rows = [
        json.loads(l) for l in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    screens = {}
    for r in rows:
        if r["type"] == "checkpoint":
            with Image.open(root / f"frames/{r['frame_id']:04}.png") as img:
                screens[r["name"]] = img.convert("RGB")
    evidence = measure(screens)

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    (stop,) = of("stopped")
    (cut,) = of("interrupt")
    (block,) = [r for r in of("chunk_end") if r["stop_reason"] == "interrupt"]
    stale = sum(
        d["seq"] > cut["seq"] and d["plan_id"] == cut["old_plan_id"]
        for d in of("dispatch")
    )
    released = [e["button"] for e in of("cleanup")] == ["middle"] and not block[
        "held_after"
    ]
    released = released and [r["middle_up"] for r in of("release_check")] == [True]
    count = block["executed_count"]
    result = {
        "passed": evidence["verified"]
        and stale == 0
        and released
        and 1 < count < 6
        and len(of("rejected")) == 1
        and len(of("closed")) == 1
        and not of("video_gap")
        and (root / "screen.mp4").stat().st_size > 0,
        "mask": [int(i < count) for i in range(6)],
        "released": released,
        "stale_dispatches": stale,
        "stop_ms": round(stop["stopped_ms"] - stop["received_ms"], 3),
        "evidence": evidence,
    }
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result
