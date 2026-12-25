"""Read-only episode report derived from the ordered event log."""

import json
from math import ceil
from pathlib import Path


def metrics(rows):
    def p95(values):
        return (
            round(sorted(values)[ceil(len(values) * 0.95) - 1], 3) if values else None
        )

    stops = {}
    stale = 0
    latencies = []
    errors = []
    frames = {}
    ages = []
    calls = {}
    for n, event in enumerate(rows, 1):
        if event["seq"] != n:
            raise ValueError("sequence gap")
        kind = event["type"]
        t = event["timestamp_ms"]
        if kind == "interrupt":
            stops[event["old_plan_id"]] = t
        elif kind == "stopped":
            latencies.append(t - stops[event["old_plan_id"]])
        elif kind == "frame":
            frames[event["frame_id"]] = event.get("capture_ms", t)
        elif kind == "dispatch":
            stale += int(event["plan_id"] in stops)
            errors.append(abs(t - event["due_ms"]))
            ages.append(t - frames[event["frame_id"]])
        elif kind == "candidate":
            key = str(event["level"])
            calls[key] = calls.get(key, 0) + 1
    return {
        "dispatches": len(errors),
        "stale_dispatches": stale,
        "stop_p95_ms": p95(latencies),
        "dispatch_error_p95_ms": p95(errors),
        "observation_age_p95_ms": p95(ages),
        "candidate_counts": calls,
        "video_drops": sum(r["type"] == "video_gap" for r in rows),
    }


def report(root):
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    return metrics(rows)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("episode", type=Path)
    print(json.dumps(report(parser.parse_args().episode), indent=2))
