import json
from pathlib import Path


def export(path):
    """One training example per proposal. Preserve actual dispatch times and masks."""
    chunks = {}
    frames = {}
    held = set()
    for line in Path(path).read_text("utf8").splitlines():
        row = json.loads(line)
        if row["type"] == "frame":
            frames[row["frame_id"]] = row["path"]
        if row["type"] == "cleanup":
            held.discard(row["button"])
        if "chunk_id" not in row:
            continue
        cid = row["chunk_id"]
        if row["type"] == "prediction":
            chunks[cid] = {
                "chunk_id": cid,
                "plan_id": row["plan_id"],
                "frame_id": row["frame_id"],
                "observation": frames.get(row["frame_id"]),
                "held_before": sorted(held),
                "source": "agent",
                "mask": [0] * len(row["slices"]),
                "events": [],
            }
        elif row["type"] == "dispatch":
            chunks[cid]["events"].append(row)
        elif row["type"] == "ack":
            chunks[cid]["mask"][row["slice_id"]] = 1
        elif row["type"] == "chunk_end":
            chunk = chunks.pop(cid)
            held = set(row["held_after"])
            chunk["held_after"] = sorted(held)
            if row["stop_reason"] != "unknown":
                chunk["stop_reason"] = row["stop_reason"]
                yield chunk


def replay(chunk):
    from core.action_chunk import Slice, validate

    items = [e for e in chunk["events"] if chunk["mask"][e["slice_id"]]]
    if not items:
        return ()
    start = items[0]["timestamp_ms"]
    actions = tuple(
        Slice(e["timestamp_ms"] - start, e["op"], e["value"]) for e in items
    )
    validate(actions)
    return actions
