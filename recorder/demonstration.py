"""Label an explicitly declared, task-local demonstration. Never infer provenance from DOM flags."""

import json
from math import isfinite

from recorder.evidence import require
from recorder.windows import windows

COMMON = {"seq", "op", "timestamp_ms"}
POINTER = {"x", "y", "dx", "dy", "width", "height", "buttons"}


def validate_rows(rows):
    require(0 < len(rows) <= 100000, "empty or excessive input")
    for row in rows:
        op = row["op"]
        fields = set(row) - COMMON
        require(
            COMMON <= set(row)
            and type(row["seq"]) is int
            and type(row["timestamp_ms"]) in (int, float)
            and 0 <= row["timestamp_ms"] <= 600000,
            "event shape",
        )
        if op == "gap":
            require(not fields or fields == POINTER, "invalid gap")
            continue
        if op in ("keydown", "keyup", "repeat"):
            require(
                fields == {"key"} and row["key"] in ("KeyW", "KeyA", "KeyS", "KeyD"),
                "outside task keys",
            )
            continue
        if op == "wheel":
            require(
                fields == {"dx", "dy", "unit"} and row["unit"] in (0, 1, 2),
                "unexpected wheel",
            )
        else:
            require(
                op in ("down", "move", "up")
                and fields == POINTER
                and row["width"] == 800
                and row["height"] == 360
                and row["buttons"] == int(op != "up"),
                "unexpected pointer event",
            )
        require(
            all(
                type(row[k]) in (int, float) and isfinite(row[k]) and abs(row[k]) < 1e6
                for k in fields
            ),
            "invalid units",
        )


def assess(rows, *, source, horizon_ms=200):
    if source not in ("agent", "human"):
        raise ValueError("explicit source required")
    validate_rows(rows)
    segments = list(windows(rows, source=source, horizon_ms=horizon_ms))
    failed = any(s.get("reason") in ("gap", "truncated") for s in segments)
    failed |= any(s.get("reason") == "end" and s["held_after"] for s in segments)
    failed |= not any(r["op"] == "move" for r in rows)
    return {
        "passed": not failed,
        "source": source,
        "events": len(rows),
        "windows": len(segments),
        "reason": "incomplete gesture" if failed else "",
        "quality": "quarantined" if failed else "complete",
    }, ([] if failed else segments)


def export(root, *, source):
    path = root / "motion.jsonl"
    require(path.stat().st_size <= 32 * 1024 * 1024, "record too large")
    rows = [json.loads(s) for s in path.read_text("utf8").splitlines()]
    result, segments = assess(rows, source=source)
    if segments:
        with (root / (source + "-windows.jsonl")).open("x", encoding="utf8") as out:
            for s in segments:
                out.write(json.dumps(s) + "\n")
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result
