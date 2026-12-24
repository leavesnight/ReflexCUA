import json
from pathlib import Path


def export(path):
    """One training example per proposal. Preserve actual dispatch times and masks."""
    chunks = {}
    for line in Path(path).read_text("utf8").splitlines():
        row = json.loads(line)
        if "chunk_id" not in row:
            continue
        cid = row["chunk_id"]
        if row["type"] == "prediction":
            chunks[cid] = {
                "chunk_id": cid,
                "plan_id": row["plan_id"],
                "frame_id": row["frame_id"],
                "mask": [0] * len(row["slices"]),
                "events": [],
            }
        elif row["type"] == "dispatch":
            chunks[cid]["events"].append(row)
        elif row["type"] == "ack":
            chunks[cid]["mask"][row["slice_id"]] = 1
        elif row["type"] == "chunk_end":
            chunk = chunks.pop(cid)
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
