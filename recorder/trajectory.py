"""Export a portable trajectory next to its evidence. Never change the raw recording."""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image

from adapters.base import point
from recorder.chunk_export import chunks
from recorder.duplex_check import check_dialogue, of, video
from recorder.duplex_media import sample_number, write_json
from recorder.evidence import asset, load, read_episode, require

FILES = (
    "manifest.json",
    "clock.json",
    "events.jsonl",
    "verdict.json",
    "receipts.json",
    "receipt.json",
    "artifacts/receipt.json",
    "artifacts/quote.csv",
    "motion.jsonl",
    "chunks.jsonl",
    "pointer-windows.jsonl",
    "screen.mp4",
    "audio.json",
    "agent.wav",
    "user.wav",
    "audio/user.wav",
    "audio/agent.wav",
    "timeline.json",
)
GOALS = {
    "quote": "第一项 90 元，第二项 180 元，导出一次报价单。",
    "motion": "在画布上水平向右拖动。",
    "beacon": "选择带白色十字的目标。",
    "blender": "切到正视图，再旋转视角。",
    "blender_color": "把立方体材质改成红色。",
    "blender_stretch": "横向拉伸立方体。",
}


def task_goal(meta):
    if meta["task"] == "rename":
        return f"将稿件名称改为「{meta['target']}」并保存一次。"
    return GOALS.get(meta["task"])


def fingerprint(root, rows):
    paths = {r["path"] for r in of(rows, "frame")}
    paths.update(p for p in FILES if (root / p).exists())
    hashes = {}
    for name in sorted(paths):
        with asset(root, name).open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def check_outcome(root, meta, rows, verdict):
    """Recompute GUI effects using the same evidence required by the task."""
    from recorder.dataset import approved

    task = meta["task"]
    if task == "todo":
        return  # verify() already recomputed both end-of-turn receipts.
    if task == "quote":
        from tasks.quote.verify import measure

        if meta["mode"] == "gui_only":
            from recorder.audit import validate_audit

            validate_audit(root, meta, rows)
        require(
            len(list((root / "artifacts").glob("*.csv"))) == 1
            and asset(root, "artifacts/quote.csv")
            and measure(root, meta["case"] != "normal") == verdict,
            "quote verdict mismatch",
        )
        return
    if task == "rename":
        from tasks.rename.verify import measure

        if (root / "artifacts/receipt.json").exists():
            asset(root, "artifacts/receipt.json")
        require(measure(root) == verdict, "rename verdict mismatch")
        return
    blocks = list(chunks(rows))
    require(
        verdict["passed"] is True and verdict.get("task_success", True) is True,
        "unverified task",
    )
    if task == "motion":
        path = [
            json.loads(line)
            for line in asset(root, "motion.jsonl").read_text("utf8").splitlines()
        ]
        require(
            len(path) == verdict["events"]
            and path[0]["op"] == "down"
            and path[-1]["op"] == "up"
            and path[-1]["buttons"] == 0
            and verdict["released"]
            and len(blocks) == 2
            and verdict["executed_count"] == sum(blocks[-1]["mask"]),
            "unconfirmed pointer movement",
        )
    approved(root, meta, rows, verdict, blocks)


def evidence(root):
    meta = load(root, "manifest.json")
    if meta["task"] == "todo":
        from tasks.todo.verify import verify

        require(not (root / "INCOMPLETE").exists(), "incomplete session")
        verdict = verify(root)
        require(verdict == load(root, "verdict.json"), "TodoMVC receipt changed")
        rows = [
            json.loads(line)
            for line in asset(root, "events.jsonl").read_text("utf8").splitlines()
        ]
    else:
        meta, rows, verdict = read_episode(root)
    profile = meta.get("capture_profile")
    timeline = None
    if profile is not None:
        require(
            profile in ("duplex/1", "screen/1")
            and (
                meta["task"] in ("blender_color", "quote") and meta["mode"] == "fixture"
                if profile == "duplex/1"
                else meta["mode"] in ("fixture", "gui_only")
            ),
            "unknown capture profile",
        )
        timeline = video(root, meta, rows)
        if profile == "duplex/1":
            require(
                meta["audio_tracks"] == ["user", "agent"]
                and meta["speech_source"] == "digital_wav",
                "invalid speech source",
            )
            check_dialogue(root, meta, rows, verdict, timeline)
        else:
            require(
                not of(rows, "audio")
                and not of(rows, "utterance")
                and not meta["audio_tracks"],
                "unexpected audio",
            )
            check_outcome(root, meta, rows, verdict)
    else:
        require(
            not (root / "timeline.json").exists() and not of(rows, "utterance"),
            "missing profile",
        )
    return meta, rows, verdict, timeline


def action(event, size):
    """External coordinates use width/height. Retain the exact physical pixel for replay."""
    op, value = event["op"], event["value"]
    if op in ("click", "move"):
        px = list(point(value, size))
        require(px == event.get("pixel_xy", px), "wrong native coordinates")
        x, y = (round(p * 1000 / span) for p, span in zip(px, size, strict=True))
        return {
            "type": "left_click" if op == "click" else "move_to",
            "x": x,
            "y": y,
            "pixel_xy": px,
        }
    if op == "type":
        return {"type": "type", "text": value, "enter": False}
    if op == "hotkey":
        keys = [("ctrl" if k == "Control" else k.lower()) for k in value.split("+")]
        return (
            {"type": "hotkey", "keys": keys}
            if len(keys) > 1
            else {"type": "key_press", "key": value}
        )
    if op == "wait":
        return {"type": "wait", "ms": value}
    if op == "wheel":
        return {"type": "scroll", "dx": value[0], "dy": value[1]}
    require(op in ("down", "up", "keydown", "keyup"), "unmapped input")
    return {"type": op, "value": value}


def gesture(items, previous, release):
    """Describe the executed path, keeping a controller release out of agent actions."""
    chunk = {"type": "action_chunk", "events": items}
    start = 1 if items[0]["type"] == "move_to" else 0
    down = items[start]
    if down["type"] != "down":
        return chunk
    origin = items[0] if start else previous
    if not origin or origin["type"] != "move_to":
        return chunk
    end = items[-1]
    lifted = end["type"] == "up" and end["value"] == down["value"]
    moves = items[start + 1 : -1] if lifted else items[start + 1 :]
    if not moves or not all(a["type"] == "move_to" for a in moves):
        return chunk
    if not lifted and (not release or release["button"] != down["value"]):
        return chunk
    stop = end["offset_ms"] if lifted else release["offset_ms"]
    target = moves[-1]
    return {
        **chunk,
        "type": "drag",
        "button": down["value"],
        "x1": origin["x"],
        "y1": origin["y"],
        "x2": target["x"],
        "y2": target["y"],
        "pixel_xy": origin["pixel_xy"],
        "end_pixel_xy": target["pixel_xy"],
        "ms": round(stop - down["offset_ms"], 3),
        "release": "agent" if lifted else "system",
    }


def steps(root, rows, size, t0):
    frames = {r["frame_id"]: r for r in of(rows, "frame")}
    digests = {}

    def pixels(path):
        if path not in digests:
            with Image.open(asset(root, path)) as im:
                digests[path] = hashlib.sha256(im.convert("RGB").tobytes()).digest()
        return digests[path]

    result, cancelled = [], []
    decisions = {
        r["frame_id"]: r for r in of(rows, "decision_received") if "annotation" in r
    }
    requests = {r["chunk_id"]: r for r in of(rows, "prediction")}
    for block in chunks(rows):
        events = block["events"]
        if block["cancelled_from"] is not None:
            cancelled.append(
                {
                    k: block[k]
                    for k in (
                        "chunk_id",
                        "plan_id",
                        "cancelled_from",
                        "stop_reason",
                        "mask",
                    )
                }
            )
        if not events:
            continue
        start = events[0]["timestamp_ms"]
        pre = frames[block["frame_id"]]
        post = frames.get(block["post_frame_id"])
        if post is None and block["stop_reason"] == "interrupt":
            # A real observation after release may be used as an outcome only.
            stopped = False
            for row in rows[events[-1]["seq"] :]:
                if row["type"] in ("dispatch", "prediction", "resume", "closed"):
                    break
                if row["type"] == "stopped" and row["old_plan_id"] == block["plan_id"]:
                    stopped = True
                if stopped and row["type"] == "frame":
                    post = row
                    break
        # A settled frame taken before the next prediction is better than an
        # immediate ACK frame. Never cross a plan change or another GUI action.
        if post:
            for row in rows[post["seq"] :]:
                if row["type"] in (
                    "prediction",
                    "interrupt",
                    "replan",
                    "goal",
                    "dispatch",
                    "closed",
                ):
                    break
                if row["type"] == "frame" and row["plan_id"] == block["plan_id"]:
                    post = row
        require(
            pre["timestamp_ms"] <= block["prediction_ms"] <= start
            and (
                not post
                or post["seq"] > events[-1]["seq"]
                and post.get("capture_ms", post["timestamp_ms"])
                >= events[-1]["timestamp_ms"]
            ),
            "screenshot ordering",
        )
        items = [
            {**action(e, size), "offset_ms": round(e["timestamp_ms"] - start, 3)}
            for e in events
        ]
        if len(items) == 1:
            cmd = items[0]
            del cmd["offset_ms"]
            if cmd["type"] == "wait":
                cmd["ms"] = requests[block["chunk_id"]]["slices"][0]["at_ms"]
        else:
            release = next(
                (
                    {
                        "button": e["button"],
                        "offset_ms": round(e["timestamp_ms"] - start, 3),
                    }
                    for e in rows[
                        events[-1]["seq"] : post["seq"] if post else events[-1]["seq"]
                    ]
                    if e["type"] == "cleanup"
                ),
                None,
            )
            previous = next(
                (
                    s["action"]
                    for s in reversed(result)
                    if s["plan_id"] == block["plan_id"]
                    and s["action"]["type"] not in ("key_press", "wait")
                ),
                None,
            )
            cmd = gesture(items, previous, release)
        label, score = None, None
        if pre["frame_id"] in decisions:
            decision = decisions[pre["frame_id"]]
            label, score = (
                decision["annotation"]["label"],
                decision["annotation"]["confidence"],
            )
            require(
                pre["seq"] < decision["seq"] < requests[block["chunk_id"]]["seq"]
                and isinstance(label, str)
                and 1 <= len(label.strip()) <= 160
                and label.isprintable()
                and type(score) in (int, float)
                and 0 <= score <= 1,
                "unbound action label",
            )
        result.append(
            {
                "step_idx": len(result) + 1,
                "timestamp_ms": round(start - t0, 3),
                "obs_screenshot": pre["path"],
                "obs_ms": round(pre["timestamp_ms"] - t0, 3),
                "reasoning": label,
                "action": cmd,
                "post_screenshot": post["path"] if post else None,
                "post_ms": round(post["timestamp_ms"] - t0, 3) if post else None,
                "state_changed": pixels(pre["path"]) != pixels(post["path"])
                if post
                else None,
                "step_confidence": score,
                "chunk_id": block["chunk_id"],
                "plan_id": block["plan_id"],
                "executed_count": len(events),
                "mask": block["mask"],
                "stop_reason": block["stop_reason"],
            }
        )
    return result, cancelled


def speech(rows, t0):
    turns = []
    for r in of(rows, "utterance"):
        turns.append(
            {
                "timestamp_ms": round(r["start_ms"] - t0, 3),
                "end_ms": round(r["end_ms"] - t0, 3),
                "speaker": r["speaker"],
                "role": r["role"],
                "modality": "audio" if r["truncated"] else "audio_and_text",
                "content": r["content"],
                "audio_uri": f"audio/{r['speaker']}.wav",
                "audio_start_sample": sample_number(r["start_ms"] - t0),
                "samples": r["samples"],
                "truncated": r["truncated"],
                "plan_id": r["plan_id"],
                "origin": r["origin"],
                "text_source": "asr"
                if r["role"] == "interrupt"
                else None
                if r["truncated"]
                else "script",
            }
        )
    return sorted(turns, key=lambda x: x["timestamp_ms"])


def controls(rows, t0, task):
    kinds = {
        "speech_activity",
        "interrupt",
        "stopped",
        "resume",
        "rejected",
        "transcript",
        "playback_end",
        "submit",
        "cleanup",
    }
    result = []
    for row in rows:
        if row["type"] not in kinds:
            continue
        kind = row["type"]
        if task == "todo" and kind == "interrupt":
            kind = "turn_boundary"
        if kind == "playback_end" and row["reason"] == "revoked":
            kind = "playback_cut"
        record = {
            "type": kind,
            "timestamp_ms": round(row["timestamp_ms"] - t0, 3),
            "source": row["source"],
        }
        if kind == "interrupt" and row["source"] == "script_text":
            record["content"] = row["text"]
        for key in (
            "old_plan_id",
            "plan_id",
            "played_samples",
            "requested_samples",
            "button",
        ):
            if key in row:
                record[key] = row[key]
        result.append(record)
    return result


def build(root, review=None):
    root = Path(root)
    meta, rows, verdict, timeline = evidence(root)
    return assemble(root, meta, rows, verdict, timeline, review)


def assemble(root, meta, rows, verdict, timeline, review=None, *, legacy=False):
    t0 = timeline["origin_ms"] if timeline else 0
    task = meta["task"]
    size = [meta["width"], meta["height"]]
    actions, cancelled = steps(root, rows, size, t0)
    if task == "beacon" and meta.get("input") == "win32-key":
        for s in actions:
            if s["action"]["type"] == "type":
                s["action"] = {"type": "key_press", "key": s["action"]["text"]}
    if timeline:
        require(
            all(
                s["post_ms"] is not None
                and 0
                <= s["obs_ms"]
                <= s["timestamp_ms"]
                <= s["post_ms"]
                <= timeline["duration_ms"]
                for s in actions
            ),
            "unpaired or out-of-range step",
        )
    goal_events = of(rows, "goal")
    goal = goal_events[0]["goal"] if goal_events else task_goal(meta)
    updates = goal_events[1:]
    if task == "quote" and not updates:
        updates = [
            {**r, "goal": r["text"]}
            for r in of(rows, "interrupt")
            if r["source"] == "script_text"
        ]
    events = speech(rows, t0)
    issues = []
    if legacy:
        issues.append("unverified_legacy_receipts")
    if not timeline:
        issues.append("video_clock_unavailable")
    if not (root / "screen.mp4").exists():
        issues.append("no_video")
    if not events:
        issues.append("no_duplex_audio")
    if not of(rows, "window"):
        issues.append("no_recorded_window_title")
    if not goal_events:
        issues.append("goal_from_task_definition")
    if not actions or any(not s["post_screenshot"] for s in actions):
        issues.append("incomplete_steps")
    digest = fingerprint(root, rows)
    passed = verdict.get("passed") is True and verdict.get("task_success", True) is True
    item = {
        "trajectory_id": meta.get("episode_id") or "traj_" + digest[:24],
        "screen_resolution": size,
        "coord_norm_scale": 1000,
        "video_uri": "screen.mp4" if (root / "screen.mp4").is_file() else None,
        "goal": goal,
        "goal_updates": [
            {
                "timestamp_ms": round(r["timestamp_ms"] - t0, 3),
                "goal": r["goal"],
                "plan_id": r["plan_id"],
            }
            for r in updates
        ],
        "steps": actions,
        "full_duplex_events": events,
        "control_events": controls(rows, t0, task),
        "cancelled_chunks": cancelled,
        "verifier": {
            "passed": passed,
            "score": float(verdict.get("score", int(passed))) if passed else 0.0,
            "tier": None,
            "failure_tags": [],
            "test_passed": verdict["passed"],
            "evidence_uri": "verdict.json",
            "rechecked": timeline is not None,
        },
        "capture": {
            "task": task,
            "case": meta.get("case"),
            "platform": meta["platform"],
            "mode": meta.get("mode", "fixture"),
            "profile": meta.get("capture_profile"),
            "window_title": of(rows, "window")[0]["title"]
            if of(rows, "window")
            else None,
            "video_t0_ms": t0 if timeline else None,
            "timeline_uri": "timeline.json" if timeline else None,
            "clock": "video" if timeline else "events_only",
            "annotation_source": None,
            "evidence_sha256": digest,
            "issues": issues,
        },
    }
    if actions and all(s["reasoning"] for s in actions):
        item["capture"]["annotation_source"] = "controller_at_decision"
    if review is not None:
        from recorder.grading import annotate

        annotate(item, review)
    elif actions and item["capture"]["annotation_source"] is None:
        issues.append("needs_step_review")
    return item


def publish(root, review=None):
    item = build(root, review)
    if review is not None:
        write_json(root / "step_review.json", review)
    write_json(root / "trajectory.json", item)
    return item


def verify(root):
    item = load(root, "trajectory.json")
    review = (
        load(root, "step_review.json") if (root / "step_review.json").exists() else None
    )
    expected = build(root, review)
    require(
        json.dumps(item, sort_keys=True, allow_nan=False)
        == json.dumps(expected, sort_keys=True, allow_nan=False),
        "trajectory or evidence changed",
    )
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episode", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--verify", action="store_true")
    group.add_argument(
        "--review", type=Path, help="Apply a review bound to the source fingerprint"
    )
    group.add_argument("--template", type=Path, help="Write a new blank review form")
    args = parser.parse_args()
    root = args.episode
    if args.verify:
        result = verify(root)
    elif args.template:
        from recorder.grading import template

        result = build(root)
        write_json(args.template, template(result))
    elif args.review:
        from recorder.grading import apply_review

        result = apply_review(root, args.review)
    else:
        result = publish(root)
    print(
        json.dumps(
            {
                "id": result["trajectory_id"],
                "steps": len(result["steps"]),
                "turns": len(result["full_duplex_events"]),
                "issues": result["capture"]["issues"],
                "verifier": result["verifier"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
