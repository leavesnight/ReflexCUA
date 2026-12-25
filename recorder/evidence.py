"""Strict preflight for offline replay, review and positive training samples."""

import json
import math
from pathlib import Path

from PIL import Image

from adapters.base import point
from core.action_chunk import (
    BLENDER,
    CANVAS,
    MATERIAL,
    POINTER,
    QUOTE,
    RENAME,
    Slice,
    validate,
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def asset(root, name):
    path = root / name
    require(
        path.is_file()
        and not path.is_symlink()
        and path.resolve().is_relative_to(root.resolve()),
        "missing or external asset",
    )
    return path


def load(root, name):
    return json.loads(asset(root, name).read_text("utf8"))


def check_events(rows, policy, root=None, size=None):
    last_t = 0
    plan = 1
    frame = None
    previous = 0
    held = set()
    pending = None
    current = None
    paused = False
    stopped = set()
    owner = "agent"
    closed = False
    cid = 0
    for seq, r in enumerate(rows, 1):
        t, k = r["timestamp_ms"], r["type"]
        require(
            r["source"] in ("system", "agent", "operator", "asr", "script_text"),
            "unknown event origin",
        )
        require(
            not closed
            and type(r["seq"]) is int
            and r["seq"] == seq
            and type(t) in (int, float)
            and math.isfinite(t)
            and t >= last_t,
            "event order or timestamp",
        )
        last_t = t
        if k == "ownership":
            owner = r["owner"]
            require(owner in ("human", "paused", "agent"), "unknown ownership")
            require(owner != "agent" or not paused, "premature handback")
        elif k == "interrupt":
            require(
                r["old_plan_id"] == plan and r["plan_id"] == plan + 1,
                "interrupt version",
            )
            stopped.add(plan)
            paused = True
            plan += 1
        elif k == "stopped":
            require(
                not held and pending is None and r["old_plan_id"] in stopped,
                "invalid stop",
            )
            stopped.remove(r["old_plan_id"])
        elif k == "replan":
            require(
                not paused and not held and not current and r["plan_id"] == plan + 1,
                "plan change",
            )
            plan += 1
        elif k == "resume":
            require(
                not held
                and not stopped
                and paused
                and r["plan_id"] == plan
                and frame
                and frame["plan_id"] == plan,
                "unverified resume",
            )
            paused = False
        elif k == "frame":
            n = r["frame_id"]
            require(
                type(n) is int
                and n == previous + 1
                and r["path"] == f"frames/{n:04}.png"
                and r["plan_id"] <= plan
                and 0 <= r.get("capture_ms", t) <= t,
                "frame order",
            )
            previous = n
            frame = r
            if root:
                with Image.open(asset(root, r["path"])) as image:
                    require(
                        image.format == "PNG" and image.size == size, "frame dimensions"
                    )
                    image.verify()
        elif k == "prediction":
            require(r["source"] == "system", "unknown prediction origin")
            cid += 1
            require(
                frame
                and not current
                and not paused
                and frame["plan_id"] == plan == r["plan_id"]
                and frame["frame_id"] == r["frame_id"]
                and r["chunk_id"] == cid,
                "prediction context",
            )
            actions = [Slice(**s) for s in r["slices"]]
            validate(actions, policy)
            current = r
            count = 0
        elif k in ("dispatch", "ack", "chunk_end"):
            require(
                current
                and all(
                    r[key] == current[key]
                    for key in ("plan_id", "frame_id", "chunk_id")
                ),
                "chunk context",
            )
            if k == "chunk_end":
                require(
                    pending is None
                    and r["executed_count"] == count
                    and sorted(held) == r["held_after"],
                    "incomplete receipt",
                )
                if "cancelled_from" in r:
                    require(
                        r["cancelled_from"]
                        == (count if count < len(actions) else None),
                        "cancellation boundary",
                    )
                if r["stop_reason"] == "complete":
                    require(
                        count == len(actions)
                        and not paused
                        and frame["frame_id"] == r.get("post_frame_id")
                        and frame["frame_id"] > r["frame_id"]
                        and frame["plan_id"] == plan,
                        "post frame",
                    )
                else:
                    require(
                        r["stop_reason"] == "interrupt" and paused,
                        "unresolved execution",
                    )
                current = None
                continue
            require(
                r["source"] == "agent"
                and type(r["slice_id"]) is int
                and r["slice_id"] == count
                and r.get("action_id") == f"{cid}.{count}"
                and count < len(actions),
                "slice identity",
            )
            if k == "dispatch":
                require(
                    not paused
                    and owner == "agent"
                    and plan == r["plan_id"]
                    and pending is None
                    and frame["frame_id"] == r["frame_id"]
                    and (actions[count].op, actions[count].value)
                    == (r["op"], r["value"]),
                    "stale or mismatched dispatch",
                )
                pending = r
                if size is not None and "pixel_xy" in r:
                    px = (
                        list(point(r["value"], size))
                        if r["op"] in ("click", "move")
                        else None
                    )
                    require(
                        r["pixel_xy"] == px, "pixel coordinates do not match dispatch"
                    )
            else:
                require(pending is not None, "ack without dispatch")
                op, value = pending["op"], pending["value"]
                if op in ("down", "keydown", "up", "keyup"):
                    key = ("key:" if op.startswith("key") else "") + value
                    require((key in held) == op.endswith("up"), "input pairing")
                    if op.endswith("down"):
                        held.add(key)
                    else:
                        held.remove(key)
                pending = None
                count += 1
        elif k == "cleanup":
            require(r["button"] in held and r["source"] == "system", "cleanup pairing")
            held.remove(r["button"])
        elif k in (
            "video_gap",
            "audio_gap",
            "capture_error",
            "record_error",
            "adapter_fault",
            "audit_failure",
        ):
            raise ValueError("recording gap")
        elif k == "closed":
            closed = True
    require(
        closed and not current and not held and not stopped and not pending and frame,
        "incomplete session",
    )


def read_episode(root):
    root = Path(root)
    require(not (root / "INCOMPLETE").exists(), "recording unavailable")
    meta = load(root, "manifest.json")
    verdict = load(root, "verdict.json")
    policies = {
        "quote": QUOTE,
        "rename": RENAME,
        "motion": CANVAS,
        "beacon": QUOTE,
        "blender": BLENDER,
        "blender_color": MATERIAL,
        "blender_stretch": POINTER,
    }
    require(
        meta["task"] in policies
        and meta.get("mode", "fixture") in ("gui_only", "fixture", "gui")
        and meta["source"] == "fixture"
        and meta["clock"] == "monotonic_ms",
        "unsupported environment",
    )
    size = (meta["width"], meta["height"])
    require(
        (
            meta["task"] == "quote"
            and meta.get("capture_profile") == "duplex/1"
            and size == (1920, 1080)
        )
        or size
        == {
            "beacon": (800, 500),
            "blender": (1280, 800),
            "blender_color": (1280, 800),
            "blender_stretch": (1280, 800),
        }.get(meta["task"], (960, 640)),
        "unsupported dimensions",
    )
    with asset(root, "events.jsonl").open(encoding="utf8") as f:
        rows = [json.loads(line) for line in f]
    require(asset(root, "screen.mp4").stat().st_size > 0, "empty video")
    check_events(rows, policies[meta["task"]], root, size)
    return meta, rows, verdict
