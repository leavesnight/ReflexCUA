"""Build a local comparison from two or three verified TodoMVC event logs."""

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
                "reread": needles.get(index, {}).get("reread", False),
                "reviewer": needles.get(index, {}).get("reviewer", False),
                "trigger": needles.get(index, {}).get("trigger"),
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
        "decoding": meta.get("decoding", "plain"),
        "presentation": meta.get("presentation", "direct"),
        "reviewer": meta.get("reviewer"),
        "groups": groups,
        "actions": outcome["actions"],
        "passed": outcome["passed"],
        "median_ms": outcome["median_decision_ms"],
    }


def scorecard(paths, initial, manifest):
    """Validate pairing and recompute totals. The source reports do not contain images."""
    scores = []
    seeds = None
    for path in paths:
        report = json.loads(path.read_text("utf-8-sig"))
        for key in ("browser", "platform", "revision"):
            require(
                report.get(key, manifest[key]) == manifest[key],
                "incompatible benchmark",
            )
        rows = report["results"]
        seq = [r["seed"] for r in rows]
        require(
            1 <= len(seq) <= 100 and all(type(n) is int for n in seq),
            "invalid seed list",
        )
        if seeds is None:
            seeds = list(range(seq[0], seq[0] + len(seq)))
        require(seq == seeds and report["attempts"] == len(seq), "unpaired seeds")
        driver = report.get("driver", "local")
        review = report.get("reviewer")
        require(
            driver in ("local", "terminal", "pipe")
            and review in (None, "terminal", "pipe")
            and (driver == "local" or not review),
            "invalid controller",
        )
        fields = ("initial_list_correct", "first_passed", "revision_passed", "passed")
        for r in rows:
            require(r["initial_png_sha256"] == initial, "different benchmark PNG")
            targets = [
                next(i for i, (_, done) in enumerate(t["items"], 1) if done)
                for t in scenario(r["seed"])
            ]
            require(r["target_rows"] == targets, "different benchmark targets")
            require(
                all(type(r[k]) is bool for k in fields)
                and r["passed"] == (r["first_passed"] and r["revision_passed"]),
                "invalid benchmark outcome",
            )
            require(
                type(r["actions"]) is int
                and 0 <= r["actions"] <= 2 * manifest["turn_limit"],
                "invalid action count",
            )
        totals = {k: sum(r[k] for r in rows) for k in fields}
        require(
            all(report[k] == n for k, n in totals.items()), "benchmark totals disagree"
        )
        actions = sum(r["actions"] for r in rows)
        external = actions if driver != "local" else 0
        if review:
            require(
                all(
                    type(r["reviewer_actions"]) is int
                    and 0 <= r["reviewer_actions"] <= r["actions"]
                    for r in rows
                ),
                "invalid reviewer count",
            )
            external = sum(r["reviewer_actions"] for r in rows)
            require(external == report["reviewer_actions"], "review totals disagree")
        scores.append(
            {
                **totals,
                "actions": actions,
                "external": external,
                "driver": driver,
                "reviewer": review,
                "model": report.get("model"),
                "presentation": report.get("presentation", "direct"),
                "decoding": report["decoding"],
            }
        )
    return {"seeds": seeds, "rows": scores}


def build(left, right, output, labels=None, *, third=None, benchmarks=()):
    roots = [left, right] if third is None else [left, right, third]
    manifests = [load(path, "manifest.json") for path in roots]
    a = manifests[0]
    require(
        all(
            a[k] == b[k]
            for b in manifests[1:]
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
    names = labels or [s["model"] or s["driver"] for s in manifests]
    require(len(names) == len(roots), "supply a label for each run")
    lanes = [
        lane(root, images, title) for root, title in zip(roots, names, strict=True)
    ]
    starts = [l["groups"][0]["steps"][0]["image"] for l in lanes]
    require(len(set(starts)) == 1, "different initial PNGs")
    spec = {
        "lanes": lanes,
        "scores": scorecard(benchmarks, starts[0], a),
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
    p.add_argument("third", type=Path, nargs="?")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--labels", nargs="+")
    p.add_argument("--benchmarks", type=Path, nargs="+", default=())
    args = p.parse_args()
    build(
        args.left,
        args.right,
        args.output,
        args.labels,
        third=args.third,
        benchmarks=args.benchmarks,
    )
