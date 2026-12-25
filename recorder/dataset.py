"""Build an offline archive of verified action labels. No audio, video or raw logs."""

import argparse
import csv
import json
import math
import os
from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from adapters.audited_linux import PROFILE, policy_hash
from adapters.base import point as pixel_point
from core.action_chunk import BLENDER, CANVAS, QUOTE, RENAME, Slice, pixel, validate
from recorder.audit import check_archived_group, validate_audit
from recorder.chunk_export import chunks
from recorder.evidence import asset, load, read_episode, require
from recorder.windows import windows


def approved(root, meta, rows, verdict, blocks):
    """Require independent outcome evidence. Do not treat failed attempts as demonstrations."""
    task = meta["task"]

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    if (
        verdict.get("passed") is not True
        or verdict.get("task_success", True) is not True
    ):
        return {}
    outcomes = of("outcome")
    good = {}
    if task == "quote":
        changed = meta["case"] == "change"
        require(
            meta["case"] in ("normal", "change") and len(of("submit")) == 1,
            "unexpected quote",
        )
        with asset(root, "artifacts/quote.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            require(
                list(csv.reader(f))
                == [["sku", "price"], ["A", "85" if changed else "90"], ["B", "180"]],
                "quote mismatch",
            )
        require(len(of("interrupt")) == int(changed), "quote control")
        for block in blocks:
            # Never include an instruction received after the observation.
            good[block["chunk_id"]] = (
                "将 A 调为 85，B 保持 180，导出一次"
                if changed and block["plan_id"] > 1
                else "填写 A 90、B 180，导出一次"
            )
    elif task == "rename":
        target = meta["target"]
        require(
            target in ("终稿", "测试 01")
            and len(of("submit")) == 1
            and load(root, "artifacts/receipt.json")
            == {"name": target, "submissions": 1},
            "name mismatch",
        )
        focus = [b for b in blocks if b["purpose"] == "focus"]
        require(
            len(focus) == len(outcomes)
            and len(focus) > 0
            and outcomes[-1]["result"] == "success"
            and sum(o["result"] == "success" for o in outcomes) == 1
            and all(r["verified"] for r in of("rollback"))
            and sum(o["result"] == "needs_recovery" for o in outcomes)
            == len(of("rollback")),
            "unverified recovery",
        )
        require(
            [r["value"] for r in of("dispatch") if r["op"] == "type"] == [target],
            "unexpected name",
        )
        require(
            [b["purpose"] for b in blocks if b["purpose"] not in ("focus", "rollback")]
            == ["fill", "fill", "save"],
            "unexpected edit",
        )
        for b in blocks:
            if b is focus[-1] or b["purpose"] in ("fill", "save"):
                good[b["chunk_id"]] = f"将稿件名称改为「{target}」并保存一次"
    elif task == "beacon":
        receipt = load(root, "receipt.json")
        hits = receipt["clicks"]
        require(
            len(blocks) == len(outcomes) == len(hits)
            and receipt["hits"] == sum(c[2] for c in hits) == 6,
            "invalid score",
        )
        for b, outcome, hit in zip(blocks, outcomes, hits, strict=True):
            require((outcome["result"] == "success") == hit[2], "score mismatch")
            tile = outcome["tile"]
            require(
                type(tile) is int and 0 <= tile < 8 and len(b["events"]) == 1,
                "unknown tile",
            )
            x, y = 130 + 180 * (tile % 4), 232 + 145 * (tile // 4)
            event = b["events"][0]
            if event["op"] == "type":
                require(
                    event["value"] == str(tile + 1) and hit[:2] == [x, y],
                    "incorrect key",
                )
            else:
                require(
                    event["op"] == "click"
                    and hit[:2]
                    == [pixel(event["value"][0], 800), pixel(event["value"][1], 500)]
                    and abs(hit[0] - x) < 76
                    and abs(hit[1] - y) < 60,
                    "incorrect click",
                )
            if hit[2]:
                good[b["chunk_id"]] = "选择带白色十字的目标"
    elif task == "blender_stretch":
        from tasks.blender.stretch import measure

        require(measure(root, rows)["passed"], "stretch evidence")
        # Platform messages here form a single burst, not a measured demonstration.
        return {}
    elif task == "blender_color":
        from tasks.blender.material import measure

        # Goal changes are evaluated as a sequence. Keep them out of single-goal labels.
        require(measure(root, meta["case"], rows)["passed"], "color evidence")
        return {}
    elif task == "blender":
        from PIL import Image

        from tasks.blender.verify import measure

        screens = {}
        for r in of("checkpoint"):
            with Image.open(asset(root, f"frames/{r['frame_id']:04}.png")) as image:
                screens[r["name"]] = image.convert("RGB")
        require(
            measure(screens)["verified"]
            and [r["middle_up"] for r in of("release_check")] == [True]
            and [e["button"] for e in of("cleanup")] == ["middle"]
            and len(of("interrupt")) == 1,
            "unverified Blender state",
        )
        require(
            [r["value"] for r in of("dispatch") if r["op"] == "hotkey"]
            == ["Escape", "KP_1", "KP_1", "s", "2", "Return", "Control+z"],
            "Blender keys",
        )
        for b in blocks:
            if b["plan_id"] == 1 and b["events"][0]["value"] != "Escape":
                good[b["chunk_id"]] = "切到正视图，再按住中键旋转视角"
            elif b["plan_id"] == 2:
                good[b["chunk_id"]] = "恢复正视图，把立方体放大至两倍，再撤销缩放"
    elif task == "motion":
        if meta["case"] == "replay":
            return {}
        with asset(root, "motion.jsonl").open(encoding="utf8") as f:
            path = [json.loads(line) for line in f]
        require(
            list(windows(path, source="agent"))
            and path[-1]["op"] == "up"
            and path[-1]["buttons"] == 0
            and len(blocks) == 2,
            "motion evidence",
        )
        observed = blocks[1]["events"]
        extra = int(observed[-1]["op"] != "up")
        require(
            len(path) == len(observed) + extra and len(of("cleanup")) == extra,
            "motion length",
        )
        x, y = blocks[0]["events"][0]["value"]
        origin_x, origin_y = pixel(x, 960), pixel(y, 640)
        for event, point in zip(observed, path[: len(observed)], strict=True):
            require(event["op"] == point["op"], "motion order")
            if event["op"] == "move":
                x, y = event["value"]
            require(
                (pixel(x, 960) - origin_x, pixel(y, 640) - origin_y)
                == (point["x"] - path[0]["x"], point["y"] - path[0]["y"]),
                "trajectory mismatch",
            )
        good = {b["chunk_id"]: "在练习画布上水平向右拖动" for b in blocks}
    return good


def examples(root, *, audited=False):
    meta, rows, verdict = read_episode(root)
    require(
        meta.get("capture_profile") != "duplex/1",
        "use recorder.trajectory for duplex captures",
    )
    require(
        (meta.get("mode") == "gui_only") == audited,
        "cannot mix audited and fixture episodes",
    )
    proofs = validate_audit(root, meta, rows) if audited else {}
    blocks = list(chunks(rows))
    good = approved(root, meta, rows, verdict, blocks)
    frames = {r["frame_id"]: r for r in rows if r["type"] == "frame"}
    samples = []
    for b in blocks:
        frame = frames[b["frame_id"]]
        if b["chunk_id"] not in good or not any(b["mask"]):
            continue
        events = b["events"]
        goal = good[b["chunk_id"]]
        require(
            frame["timestamp_ms"] <= b["prediction_ms"] <= events[0]["timestamp_ms"],
            "future observation",
        )
        labels = [
            {
                "op": r["op"],
                "value": r["value"],
                "pixel_xy": pixel_point(r["value"], (meta["width"], meta["height"]))
                if r["op"] in ("click", "move")
                else None,
                "slice": r["slice_id"],
                "offset_ms": round(r["timestamp_ms"] - b["prediction_ms"], 4),
            }
            for r in events
            if b["mask"][r["slice_id"]]
        ]
        samples.append(
            {
                "chunk_id": b["chunk_id"],
                "source": "agent",
                "surface": [meta["width"], meta["height"]],
                "input": {
                    "goal": goal,
                    "image": b["observation"],
                    "held": b["held_before"],
                    "available_ms": frame["timestamp_ms"],
                    "prediction_ms": b["prediction_ms"],
                },
                "label": {
                    "actions": labels,
                    "mask": b["mask"],
                    "cancelled_from": b["cancelled_from"],
                    "held_after": b["held_after"],
                },
            }
        )
    if audited:
        require(len(proofs) == len(samples), "unverified or incomplete decisions")
        for sample in samples:
            sample["proof"] = proofs[sample["chunk_id"]]
    return meta, samples, len(blocks) - len(samples)


def discover(paths):
    seen = set()
    for path in paths:
        require(path.is_dir(), "missing episode directory")
        manifests = (
            [path / "manifest.json"]
            if (path / "manifest.json").is_file()
            else sorted(path.rglob("manifest.json"))
        )
        require(manifests, "no episodes found")
        for m in manifests:
            root = m.parent.resolve()
            require(root.is_relative_to(path.resolve()), "external episode")
            if root not in seen:
                seen.add(root)
                yield root


def build(paths, output):
    return _publish(paths, output, audited=False)


def digest_file(path):
    with Path(path).open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def publish_audited(paths, output):
    """Internal producer. Consumers must authenticate the pin out of band."""
    return _publish(paths, output, audited=True)


def _publish(paths, output, *, audited):
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "tmp.zip"
        result = _write(paths, stage, audited=audited)
        pin = digest_file(stage) if audited else None
        require(result == verify_archive(stage, audit_pin=pin), "archive self-check")
        # Publish only complete, verified archives. Never overwrite a previous capture.
        os.link(stage, output)
        return {**result, "audit_pin": pin} if audited else result


def _write(paths, output, *, audited):
    tasks = Counter()
    total = excluded = 0
    index = []
    digest = {}
    ids = set()
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for root in discover(paths):
            meta, samples, skipped = examples(root, audited=audited)
            if audited:
                require(meta["episode_id"] not in ids, "duplicate episode identity")
                ids.add(meta["episode_id"])
            total += 1
            excluded += skipped
            for sample in samples:
                info = sample["input"]
                image = asset(root, info["image"]).read_bytes()
                key = sha256(image).hexdigest()
                name = f"frames/{key}.png"
                if name not in digest:
                    archive.writestr(name, image)
                    digest[name] = key
                info["image"] = name
                tasks[meta["task"]] += 1
                index.append(
                    json.dumps(
                        {"episode": total, "task": meta["task"], **sample},
                        ensure_ascii=False,
                    )
                )
        require(index, "no approved labels")
        data = ("".join(row + "\n" for row in index)).encode("utf8")
        digest["agent.jsonl"] = sha256(data).hexdigest()
        archive.writestr("agent.jsonl", data)
        summary = {
            "format": "reflexcua/2",
            "mode": "gui_only" if audited else "fixture",
            "profile": PROFILE if audited else None,
            "policy_hash": policy_hash() if audited else None,
            "episodes": total,
            "samples": len(index),
            "excluded": excluded,
            "per_task": dict(tasks),
            "unique_frames": len(digest) - 1,
        }
        archive.writestr(
            "manifest.json", json.dumps({**summary, "sha256": digest}, indent=2)
        )
    return summary


def verify_archive(path, *, audit_pin=None, require_gui_only=False):
    if audit_pin is not None:
        require(
            audit_pin == digest_file(path), "archive does not match trusted audit pin"
        )
    with ZipFile(path) as z:
        m = json.loads(z.read("manifest.json"))
        old = m["format"] == "reflexcua/1"
        if old:
            require("mode" not in m, "unexpected legacy mode")
            m["mode"] = "fixture"
        audited = m["mode"] == "gui_only"
        if audited:
            require(
                audit_pin is not None
                and m["profile"] == PROFILE
                and len(m["policy_hash"]) == 64,
                "trusted audit pin and supported policy required",
            )
        else:
            require(
                m["mode"] == "fixture" and not require_gui_only and audit_pin is None,
                "missing independent GUI audit",
            )
        require(
            (old or m["format"] == "reflexcua/2")
            and len(set(z.namelist())) == len(z.namelist())
            and set(z.namelist()) == {"manifest.json", *m["sha256"]},
            "archive members",
        )
        for name, digest in m["sha256"].items():
            require(
                (name == "agent.jsonl" or name == f"frames/{digest}.png")
                and sha256(z.read(name)).hexdigest() == digest,
                "checksum mismatch",
            )
        rows = z.read("agent.jsonl").splitlines()
        require(len(rows) == m["samples"] > 0, "sample count")
        counts = Counter()
        used = set()
        seen = set()
        groups = {}
        policies = {
            "quote": QUOTE,
            "rename": RENAME,
            "motion": CANVAS,
            "beacon": QUOTE,
            "blender": BLENDER,
        }
        for line in rows:
            s = json.loads(line)
            x, y = s["input"], s["label"]
            require(
                s["source"] == "agent"
                and s["task"] in policies
                and type(s["episode"]) is int
                and 1 <= s["episode"] <= m["episodes"]
                and type(s["chunk_id"]) is int
                and s["chunk_id"] > 0
                and (s["episode"], s["chunk_id"]) not in seen
                and x["image"] in m["sha256"]
                and x["image"].startswith("frames/")
                and x["available_ms"] <= x["prediction_ms"]
                and 0 < len(y["mask"]) <= 128
                and any(y["mask"])
                and all(type(b) is int and b in (0, 1) for b in y["mask"])
                and y["mask"] == sorted(y["mask"], reverse=True)
                and [a["slice"] for a in y["actions"]]
                == [i for i, b in enumerate(y["mask"]) if b],
                "invalid label",
            )
            validate(
                [Slice(0, a["op"], a["value"]) for a in y["actions"]],
                policies[s["task"]],
            )
            offsets = [a["offset_ms"] for a in y["actions"]]
            require(
                all(
                    type(t) in (int, float) and math.isfinite(t) and t >= 0
                    for t in offsets
                )
                and offsets == sorted(offsets),
                "invalid action timing",
            )
            if not old:
                size = {"blender": [1280, 800], "beacon": [800, 500]}.get(
                    s["task"], [960, 640]
                )
                boundary = y["mask"].index(0) if 0 in y["mask"] else None
                require(
                    s["surface"] == size and y["cancelled_from"] == boundary,
                    "invalid surface or stop",
                )
                for act in y["actions"]:
                    xy = (
                        list(pixel_point(act["value"], size))
                        if act["op"] in ("click", "move")
                        else None
                    )
                    require(act["pixel_xy"] == xy, "archive pixel mismatch")
            seen.add((s["episode"], s["chunk_id"]))
            counts[s["task"]] += 1
            used.add(x["image"])
            if audited:
                require(
                    s["task"] == "quote" and y["mask"] == [1],
                    "unsupported audited task",
                )
                groups.setdefault(s["episode"], []).append(s)
            else:
                require("proof" not in s, "mixed evidence")
        if audited:
            require(
                len(groups) == m["episodes"] and not m["excluded"],
                "missing audited episode",
            )
            for group in groups.values():
                check_archived_group(group, z)
        require(
            dict(counts) == m["per_task"]
            and len(used) == m["unique_frames"]
            and set(m["sha256"]) == {"agent.jsonl", *used},
            "inconsistent archive totals",
        )
        return {k: v for k, v in m.items() if k != "sha256"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--verify", type=Path)
    parser.add_argument("--audit-pin", help="Trusted digest printed by strict_quote.py")
    parser.add_argument("--require-gui-only", action="store_true")
    args = parser.parse_args()
    if args.output:
        if args.audit_pin or args.require_gui_only:
            parser.error("only strict_quote.py can collect the audited profile")
        if not args.paths:
            parser.error("provide one or more batches or episodes")
        build(args.paths, args.output)
    print(
        json.dumps(
            verify_archive(
                args.verify or args.output,
                audit_pin=args.audit_pin,
                require_gui_only=args.require_gui_only,
            ),
            indent=2,
        )
    )
