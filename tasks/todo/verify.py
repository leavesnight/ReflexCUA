"""Check the screenshot chain, dispatched actions and both UI receipts after close."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from recorder.evidence import asset, check_events, load, require
from tasks.todo.app import REF, assess, policy, scenario


def verify(root):
    meta = load(root, "manifest.json")
    receipts = load(root, "receipts.json")
    require(
        meta["task"] == "todo"
        and meta["mode"] == "fixture"
        and meta["revision"] == REF
        and (meta["width"], meta["height"]) == (960, 640),
        "unknown fixture",
    )
    turns = scenario(meta["seed"])
    rows = [
        json.loads(s)
        for s in asset(root, "events.jsonl").read_text("utf8").splitlines()
    ]
    check_events(rows, policy(meta["seed"]), root, (960, 640))

    def of(name):
        return [r for r in rows if r["type"] == name]

    goals = of("goal")
    checkpoints = of("checkpoint")
    stops = of("stopped")
    require(
        1 <= len(receipts) == len(goals) == len(checkpoints) == len(stops) <= 2,
        "wrong turn count",
    )
    frames = {f["frame_id"]: f for f in of("frame")}
    decisions = of("decision_received")
    for i, decision in enumerate(decisions, 1):
        frame = frames[decision["frame_id"]]
        require(
            decision["next_sequence"] == i
            and decision["plan_id"] == frame["plan_id"]
            and frame["seq"] < decision["seq"]
            and decision["image_sha256"]
            == hashlib.sha256(asset(root, frame["path"]).read_bytes()).hexdigest()
            and math.isfinite(decision["inference_ms"])
            and decision["inference_ms"] >= 0,
            "planner frame mismatch",
        )
    actions = of("dispatch")
    for act in actions:
        matches = [d for d in decisions if d["frame_id"] == act["frame_id"]]
        require(
            len(matches) == 1
            and matches[0]["seq"] < act["seq"]
            and act["slice_id"] == 0
            and act["op"] in ("type", "click", "hotkey", "wait"),
            "unowned action",
        )
    progress = []
    for i, record in enumerate(receipts):
        cp = checkpoints[i]
        last = frames[record["frame_id"]]
        require(
            goals[i]["goal"] == turns[i]["goal"]
            and goals[i]["plan_id"] == last["plan_id"] == i + 1
            and goals[i]["seq"] < stops[i]["seq"] < cp["seq"]
            and last["seq"] < stops[i]["seq"]
            and all(cp[k] == v for k, v in record.items())
            and last["frame_id"]
            == max(r["frame_id"] for r in frames.values() if r["seq"] < cp["seq"]),
            "checkpoint mismatch",
        )
        done = record["reason"] == "end"
        issued = [r for r in decisions if r["plan_id"] == i + 1]
        sent = [r for r in actions if r["plan_id"] == i + 1]
        if done:
            require(
                len(issued) == len(sent) + 1
                and issued[-1]["frame_id"] == last["frame_id"]
                and issued[-1]["seq"] < stops[i]["seq"],
                "missing END",
            )
        progress.append(
            {
                "plan_id": i + 1,
                "actions": len(sent),
                "reason": record["reason"],
                "passed": done and assess(record["result"], turns[i]),
            }
        )
    return {
        "passed": len(progress) == 2 and all(t["passed"] for t in progress),
        "turns": progress,
        "actions": len(actions),
        "decisions": len(decisions),
        "median_decision_ms": round(median(d["inference_ms"] for d in decisions), 2)
        if decisions
        else None,
        "initial_png_sha256": hashlib.sha256(
            asset(root, frames[1]["path"]).read_bytes()
        ).hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    report = verify(parser.parse_args().path)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)
