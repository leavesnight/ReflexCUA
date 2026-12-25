"""Read-only episode report derived from the ordered event log."""

import json
from math import ceil
from pathlib import Path
from statistics import median


def metrics(rows):
    def p95(values):
        return (
            round(sorted(values)[ceil(len(values) * 0.95) - 1], 3) if values else None
        )

    stops = {}
    confirmed = set()
    owner = "agent"
    paused = False
    ownership_violations = 0
    plan = 1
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
        if kind == "ownership":
            owner = event["owner"]
        elif kind == "replan":
            plan = event["plan_id"]
        elif kind == "resume":
            paused = False
        elif kind == "interrupt":
            stops[event["old_plan_id"]] = event.get("received_ms", t)
            plan = event["plan_id"]
            paused = True
        elif kind == "stopped":
            old = event["old_plan_id"]
            if old not in stops or old in confirmed:
                raise ValueError("unexpected stop receipt")
            confirmed.add(old)
            latency = event.get("stopped_ms", t) - stops[old]
            if latency < 0:
                raise ValueError("reversed stop time")
            latencies.append(latency)
        elif kind == "frame":
            frames[event["frame_id"]] = event.get("capture_ms", t)
        elif kind == "dispatch":
            stale += int(event["plan_id"] != plan)
            ownership_violations += int(owner != "agent" or paused)
            errors.append(abs(t - event["due_ms"]))
            ages.append(t - frames[event["frame_id"]])
        elif kind == "candidate":
            key = str(event["level"])
            calls[key] = calls.get(key, 0) + 1
    return {
        "dispatches": len(errors),
        "stale_dispatches": stale,
        "ownership_violations": ownership_violations,
        "unconfirmed_stops": len(stops) - len(confirmed),
        "stop_count": len(latencies),
        "stop_median_ms": round(median(latencies), 3) if latencies else None,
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
