"""Read old batches without touching their files or admitting them to training."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from PIL import Image

from core.action_chunk import QUOTE, Slice, validate
from recorder.duplex_check import of
from recorder.evidence import asset, load, require
from recorder.trajectory import assemble, build, verify


def legacy_quote(root):
    """The first quote recorder captured the next frame after each chunk_end.

    Pair only adjacent receipts and frames. There is no action_id or close
    receipt, so never route these through the current acceptance checks.
    """
    m = load(root, "manifest.json")
    rows = [
        json.loads(s)
        for s in asset(root, "events.jsonl").read_text("utf8").splitlines()
    ]
    require(
        m["task"] == "quote"
        and m["source"] == "fixture"
        and not m.get("mode")
        and (m["width"], m["height"]) == (960, 640)
        and not (root / "INCOMPLETE").exists()
        and not (root / "clock.json").exists()
        and rows[-1]["type"] == "frame"
        and all(
            r["seq"] == i
            and math.isfinite(r["timestamp_ms"])
            and r["timestamp_ms"] >= (rows[i - 2]["timestamp_ms"] if i > 1 else 0)
            for i, r in enumerate(rows, 1)
        ),
        "not a supported early quote",
    )
    for n, f in enumerate(of(rows, "frame"), 1):
        require(
            f["frame_id"] == n and f["path"] == f"frames/{n:04}.png",
            "invalid old frame",
        )
        with Image.open(asset(root, f["path"])) as im:
            require(im.size == (960, 640) and im.format == "PNG", "invalid image")
            im.verify()
    receipts = [
        r for r in rows if r["type"] in ("prediction", "dispatch", "ack", "chunk_end")
    ]
    require(len(receipts) > 0 and len(receipts) % 4 == 0, "partial early step")
    for i in range(0, len(receipts), 4):
        pred, act, ack, end = receipts[i : i + 4]
        require(
            [r["type"] for r in (pred, act, ack, end)]
            == ["prediction", "dispatch", "ack", "chunk_end"]
            and all(
                r["chunk_id"] == i // 4 + 1
                and r["frame_id"] == pred["frame_id"]
                and r["plan_id"] == pred["plan_id"]
                for r in (pred, act, ack, end)
            )
            and "action_id" not in act
            and "post_frame_id" not in end
            and end["stop_reason"] == "complete"
            and end["executed_count"] == 1
            and act["slice_id"] == ack["slice_id"] == 0
            and not end["held_after"],
            "unsupported early receipt",
        )
        (candidate,) = pred["slices"]
        validate([Slice(**candidate)], QUOTE)
        require(
            (act["op"], act["value"]) == (candidate["op"], candidate["value"]),
            "early dispatch mismatch",
        )
        before = of(rows[: pred["seq"] - 1], "frame")[-1]
        after = rows[end["seq"]]
        if after["type"] == "submit" and after["plan_id"] == end["plan_id"]:
            after = rows[after["seq"]]
        require(
            before["type"] == after["type"] == "frame"
            and all(
                r["type"] in ("resume", "rejected")
                for r in rows[before["seq"] : pred["seq"] - 1]
            )
            and before["frame_id"] == pred["frame_id"]
            and after["frame_id"] == pred["frame_id"] + 1
            and before["plan_id"] == after["plan_id"] == pred["plan_id"],
            "ambiguous frame pair",
        )
        # A local link for this read-only conversion, never written to events.jsonl.
        end["post_frame_id"] = after["frame_id"]
    return assemble(root, m, rows, load(root, "verdict.json"), None, legacy=True)


def inventory(bases, *, historical=False):
    known = set()
    for base in bases:
        for name in sorted(base.rglob("manifest.json")):
            root = name.parent
            if any(s.startswith(".") for s in root.relative_to(base).parts):
                continue
            m = load(root, "manifest.json")
            if historical and m.get("capture_profile"):
                continue
            if (root / "trajectory.json").exists():
                item = verify(root)
            elif (
                m.get("task") == "quote"
                and not m.get("mode")
                and not (root / "clock.json").exists()
                and not any(
                    json.loads(line)["type"] == "closed"
                    for line in asset(root, "events.jsonl")
                    .read_text("utf8")
                    .splitlines()
                )
            ):
                item = legacy_quote(root)
            else:
                item = build(root)
            key = item["capture"]["evidence_sha256"]
            if key in known:
                continue
            known.add(key)
            yield {
                "platform_path": (Path(base.name) / root.relative_to(base)).as_posix(),
                "trajectory": item,
            }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("platforms", type=Path, nargs="+")
    p.add_argument(
        "--historical", action="store_true", help="Exclude new timed profiles"
    )
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    records = list(inventory(args.platforms, historical=args.historical))
    require(records, "empty inventory")
    with args.output.open("x", encoding="utf8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n")
    print(
        {
            "count": len(records),
            "tasks": dict(Counter(r["trajectory"]["capture"]["task"] for r in records)),
            "issues": dict(
                Counter(
                    tag for r in records for tag in r["trajectory"]["capture"]["issues"]
                )
            ),
        }
    )


if __name__ == "__main__":
    main()
