"""Window canvas input using the local pointer clock. Never infer missing key-ups."""

import argparse
import json
from math import isfinite
from pathlib import Path


def windows(rows, *, source, horizon_ms=200, slices=6):
    if (
        source not in ("human", "agent")
        or not 1 <= horizon_ms <= 2000
        or not 1 <= slices <= 128
    ):
        raise ValueError("explicit source and valid horizon required")
    previous = -1
    current = None
    held = set()
    start = 0
    for seq, row in enumerate(rows, 1):
        t = row["timestamp_ms"]
        if row["seq"] != seq or not isfinite(t) or t < 0 or t < previous:
            raise ValueError("invalid monotonic stream")
        previous = t
        op = row["op"]
        if row.get("source", source) != source:
            raise ValueError("mixed source")
        if current is None:
            if op != "down":
                raise ValueError("missing drag start")
            start = t
        if t - start > 60000:
            raise ValueError("unmarked inactivity gap over a minute")
        while True:
            if current is None:
                current = {
                    "start_ms": start,
                    "source": source,
                    "horizon_ms": horizon_ms,
                    "held_before": sorted(held),
                    "mask": [0] * slices,
                    "events": [],
                }
            if t < start + horizon_ms:
                break
            current["mask"] = [1] * slices
            current["held_after"] = sorted(held)
            yield current
            current = None
            start += horizon_ms
        index = min(slices - 1, int((t - start) * slices / horizon_ms))
        if op == "gap":
            current["mask"][:index] = [1] * index
            current["held_after"] = None
            current["reason"] = "gap"
            yield current
            current = None
            held.clear()
            continue
        if op in ("keydown", "keyup", "repeat"):
            key = row["key"]
            if key not in ("KeyW", "KeyA", "KeyS", "KeyD"):
                raise ValueError("unexpected key")
            if (op == "keydown") == (key in held):
                raise ValueError("unpaired key")
            if op == "keyup":
                held.remove(key)
            else:
                held.add(key)
        elif op == "down":
            if held:
                raise ValueError("duplicate press")
            held.add("left")
        elif op == "up":
            held.remove("left")
        elif op not in ("move", "wheel"):
            raise ValueError("unknown event")
        current["events"].append({**row, "slice": index, "offset_ms": t - start})
        if op == "up":
            current["mask"][: index + 1] = [1] * (index + 1)
            current["held_after"] = sorted(held)
            current["reason"] = "end"
            yield current
            current = None
            held.clear()
    if current is not None:
        current["held_after"] = None
        current["reason"] = "truncated"
        yield current


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--source", choices=["agent", "human"], required=True)
    args = parser.parse_args()
    with args.file.open(encoding="utf8") as f:
        for sample in windows((json.loads(line) for line in f), source=args.source):
            print(json.dumps(sample))
