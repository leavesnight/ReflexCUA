"""Build a local comparison from two verified TodoMVC event logs."""

import argparse
import base64
import hashlib
import json
from pathlib import Path

from recorder.evidence import asset, load, require
from tasks.todo.app import scenario
from tasks.todo.verify import verify


def lane(root, images, title):
    outcome = verify(root)
    require(outcome == load(root, "verdict.json"), "verdict changed")
    meta = load(root, "manifest.json")
    rows = [
        json.loads(line)
        for line in asset(root, "events.jsonl").read_text("utf8").splitlines()
    ]
    needles = {r["frame_id"]: r for r in rows if r["type"] == "decision_received"}
    dispatched = {r["frame_id"]: r for r in rows if r["type"] == "dispatch"}
    times = {
        r["frame_id"]: r["slices"][0]["at_ms"]
        for r in rows
        if r["type"] == "prediction"
    }
    meta_turns = load(root, "receipts.json")
    groups = []
    for turn, receipt in zip(outcome["turns"], meta_turns, strict=True):
        steps = []
        for f in rows:
            if f["type"] != "frame" or f["plan_id"] != turn["plan_id"]:
                continue
            data = asset(root, f["path"]).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            images.setdefault(digest, base64.b64encode(data).decode("ascii"))
            index = f["frame_id"]
            action = dispatched.get(index)
            step = {
                "frame": index,
                "image": digest,
                "ms": needles.get(index, {}).get("inference_ms"),
            }
            if action:
                step.update(
                    op=action["op"], value=action["value"], target=action["pixel_xy"]
                )
                if action["op"] == "wait":
                    step["value"] = times[index]
            else:
                step["op"] = "end" if turn["reason"] == "end" else "stopped"
            steps.append(step)
        groups.append({**turn, "steps": steps, "result": receipt["result"]})
    return {
        "title": title,
        "model": meta["model"],
        "driver": meta["driver"],
        "groups": groups,
        "actions": outcome["actions"],
        "passed": outcome["passed"],
        "median_ms": outcome["median_decision_ms"],
    }


def build(left, right, output, labels=None):
    a, b = [load(path, "manifest.json") for path in (left, right)]
    require(
        all(
            a[k] == b[k]
            for k in (
                "seed",
                "revision",
                "instructions",
                "platform",
                "browser",
                "width",
                "height",
                "turn_limit",
            )
        ),
        "different evaluation conditions",
    )
    images = {}
    names = labels or [s["model"] or s["driver"] for s in (a, b)]
    lanes = [
        lane(root, images, title)
        for root, title in zip([left, right], names, strict=True)
    ]
    starts = [l["groups"][0]["steps"][0]["image"] for l in lanes]
    require(starts[0] == starts[1], "different initial PNGs")
    spec = {
        "lanes": lanes,
        "images": images,
        "seed": a["seed"],
        "initial": starts[0],
        "platform": a["platform"],
        "turns": scenario(a["seed"]),
    }
    encoded = (
        json.dumps(spec, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    template = Path(__file__).with_suffix(".html").read_text("utf8")
    with output.open("x", encoding="utf8") as f:
        f.write(template.replace("__COMPARISON__", encoded))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("left", type=Path)
    p.add_argument("right", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--labels", nargs=2)
    args = p.parse_args()
    build(args.left, args.right, args.output, args.labels)
