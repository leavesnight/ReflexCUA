"""Compile only complete drawing gestures into task-scoped CUA slices."""

from math import ceil

from core.action_chunk import CANVAS, Slice, validate
from recorder.demonstration import assess
from recorder.evidence import require


def canvas_origin(image):
    if image.size != (960, 640):
        raise ValueError("expected a 960x640 drawing page")
    rgb = image.convert("RGB")
    top = next(
        (y for y in range(80, 175) if rgb.getpixel((480, y)) == (27, 57, 70)), None
    )
    if (
        not top
        or rgb.getpixel((480, top + 359)) != (27, 57, 70)
        or rgb.getpixel((80, top + 150)) != (27, 57, 70)
    ):
        raise ValueError("drawing surface not found")
    return 80, top


def compile_gesture(rows, origin, *, source, horizon_ms=200):
    if type(horizon_ms) is not int or not 0 <= horizon_ms <= 1000:
        raise ValueError("invalid horizon")
    result, windows = assess(rows, source=source, horizon_ms=horizon_ms or 200)
    require(
        result["passed"] and sum(r["op"] == "down" for r in rows) == 1,
        "one complete drag required",
    )
    require(rows[-1]["timestamp_ms"] <= 30000, "gesture too long")

    def point(r):
        x, y = r["x"], r["y"]
        require(0 <= x < 800 and 0 <= y < 360, "outside canvas")
        return (1000 * (origin[0] + x) / 959, 1000 * (origin[1] + y) / 639)

    plans = []
    for w in windows:
        actions = []
        for event in w["events"]:
            t = event["offset_ms"]
            op = event["op"]
            if op in ("down", "up"):
                point(event)
                value = "left"
            elif op == "move":
                value = point(event)
            elif op in ("keydown", "keyup"):
                value = event["key"][-1].lower()
            elif op == "wheel":
                require(
                    event["unit"] == 0
                    and all(float(event[k]).is_integer() for k in ("dx", "dy")),
                    "pixel wheel units required",
                )
                value = (int(event["dx"]), int(event["dy"]))
            else:
                raise ValueError("key auto-repeat is not reproducible")
            actions.append(Slice(t, op, value))
        if actions:
            validate(actions, CANVAS)
            plans.append((w["start_ms"] - rows[0]["timestamp_ms"], actions))
    if horizon_ms == 0:
        plans = [
            (base + s.at_ms, [Slice(0, s.op, s.value)])
            for base, block in plans
            for s in block
        ]
    return point(rows[0]), plans


def compare(expected, actual):
    require(len(expected) == len(actual), "event count changed")
    distances = []
    timing = []
    for before, after in zip(expected, actual, strict=True):
        require(
            before["op"] == after["op"]
            and before.get("key") == after.get("key")
            and before.get("buttons") == after.get("buttons"),
            "event order or key state",
        )
        if before["op"] == "wheel":
            require(
                all(before[k] == after[k] for k in ("dx", "dy", "unit")),
                "scroll changed",
            )
        elif "x" in before:
            distances.append(max(abs(before[k] - after[k]) for k in ("x", "y")))
        timing.append(
            abs(
                (before["timestamp_ms"] - expected[0]["timestamp_ms"])
                - (after["timestamp_ms"] - actual[0]["timestamp_ms"])
            )
        )
    return {
        "events": len(expected),
        "max_axis_error_px": round(max(distances), 3),
        "timing_p95_ms": round(sorted(timing)[ceil(0.95 * len(timing)) - 1], 3),
        "passed": max(distances) <= 1,
    }
