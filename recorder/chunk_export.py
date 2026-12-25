import json
from pathlib import Path


def export(path, *, include_harness=False):
    """Transport receipts for replay. Acknowledgement alone is not a positive label."""
    with Path(path).open(encoding="utf8") as stream:
        yield from chunks(
            (json.loads(line) for line in stream), include_harness=include_harness
        )


def chunks(rows, *, include_harness=False):
    chunks = {}
    frames = {}
    held = set()
    for row in rows:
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
                "purpose": row.get("purpose", "task"),
                "prediction_ms": row["timestamp_ms"],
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
            chunk["post_frame_id"] = row.get("post_frame_id")
            chunk["cancelled_from"] = row.get(
                "cancelled_from", chunk["mask"].index(0) if 0 in chunk["mask"] else None
            )
            if row["stop_reason"] != "unknown" and (
                include_harness or chunk["purpose"] != "export"
            ):
                chunk["stop_reason"] = row["stop_reason"]
                yield chunk


def replay(chunk, *, policy=None):
    from core.action_chunk import QUOTE, Slice, validate

    items = [e for e in chunk["events"] if chunk["mask"][e["slice_id"]]]
    if not items:
        return ()
    start = items[0]["timestamp_ms"]
    actions = tuple(
        Slice(e["timestamp_ms"] - start, e["op"], e["value"]) for e in items
    )
    validate(actions, policy or QUOTE)
    return actions
