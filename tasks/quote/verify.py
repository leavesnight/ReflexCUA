import csv
import json
from pathlib import Path

from benchmarks.report import report


def measure(root, changed):
    root = Path(root)
    rows = [
        json.loads(s) for s in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    files = list((root / "artifacts").glob("*.csv"))
    expected = [["sku", "price"], ["A", "85" if changed else "90"], ["B", "180"]]
    actual = []
    if len(files) == 1:
        with files[0].open(encoding="utf-8-sig", newline="") as f:
            actual = list(csv.reader(f))
    stale = set()
    errors = []
    stops = []
    received = {}
    for r in rows:
        if r["type"] == "interrupt":
            stale.add(r["old_plan_id"])
            received[r["old_plan_id"]] = r["timestamp_ms"]
        if r["type"] == "stopped":
            stops.append(r["timestamp_ms"] - received[r["old_plan_id"]])
        if r["type"] == "dispatch" and r["plan_id"] in stale:
            errors.append("stale dispatch")
    if len(stops) != int(changed) or len(received) != int(changed):
        errors.append("interrupt count")
    if len(files) != 1 or sum(r["type"] == "submit" for r in rows) != 1:
        errors.append("submit count")
    if actual != expected:
        errors.append("price mismatch")
    if not (root / "screen.mp4").stat().st_size or not all(
        (root / r["path"]).is_file() for r in rows if r["type"] == "frame"
    ):
        errors.append("missing recording")
    result = {
        "passed": not errors,
        "score": int(not errors),
        "reason": errors,
        "evidence": actual,
        "stop_ms": stops,
        "metrics": report(root),
    }
    return result


def verify(root, changed):
    root = Path(root)
    result = measure(root, changed)
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result
