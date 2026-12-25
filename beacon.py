"""Seeded native GUI benchmark. Policies use only pixels, never target state."""

import argparse
import asyncio
import json
import platform
import sys
from pathlib import Path
from uuid import uuid4

from adapters.desktop import isolated
from benchmarks.report import report
from core.action_chunk import Slice
from core.executor import Executor
from core.router import Paused, Result, Router
from inference.local import local_planner
from perception.beacon import changed_box, inspect_frame
from policies.beacon import exact, nearest, shape
from realtime.frames import Feed
from recorder.batches import batch_dir, capture_tags
from recorder.input_stream import Trace

BASE = Path(__file__).resolve().parent


async def solve(adapter, log, planner, feed):
    ex = Executor(adapter, log)
    router = Router(log, {1: exact, 2: nearest, 3: planner}, budget_s=15)
    levels = []
    await ex.observe()

    async def inspect():
        fresh = inspect_frame(feed.refresh())
        log.emit("preflight", stage=fresh.stage, plan_id=ex.plan, frame_id=ex.frame)
        return fresh

    async def commit(level, tile):
        prior = adapter.last
        action = (
            Slice(0, "type", str(tile + 1))
            if sys.platform == "win32"
            else scene.click(tile)
        )
        log.emit("decision", level=level, plan_id=ex.plan, frame_id=ex.frame, tile=tile)
        if await ex.step(ex.plan, ex.frame, [action]) != 1:
            return Result.UNKNOWN
        new = inspect_frame(adapter.last)
        log.emit("feedback", box=changed_box(prior, adapter.last), stage=new.stage)
        if new.stage == scene.stage + 1:
            return Result.OK
        if new == scene:
            await asyncio.sleep(0.1)
            await ex.observe()
            new = inspect_frame(adapter.last)
            if new.stage == scene.stage + 1:
                return Result.OK
            if new == scene and not scene.crosses[tile]:
                return Result.MISS
        return Result.UNKNOWN

    try:
        for stage in range(6):
            scene = inspect_frame(adapter.last)
            if scene.stage != stage or sum(scene.crosses) != 1:
                raise Paused("unexpected board")
            if stage == 2:
                await ex.interrupt("pause before distractors")
                old = ex.plan - 1
                await ex.resume()
                if await ex.step(old, ex.frame, [scene.click(0)]):
                    raise RuntimeError("stale dispatch")
            level = await router.route(
                scene,
                inspect,
                commit,
                retry_safe=True,
                speculate=sum(c[1] > 150 for c in scene.colors) > 1,
            )
            levels.append(level)
        return levels
    except BaseException:
        await ex.interrupt("benchmark halted")
        raise
    finally:
        await ex.release()


async def run(root, seed, planner=shape):
    (root / "frames").mkdir()
    manifest = {
        "episode_id": uuid4().hex,
        "clock": "monotonic_ms",
        "audio_tracks": [],
        "source": "fixture",
        "width": 800,
        "height": 500,
        "task": "beacon",
        "seed": seed,
        "platform": platform.system(),
        "backend": planner.__name__,
        "mode": "fixture",
        "scale": 1,
        "reset_scope": "private_desktop",
        "size": [800, 500],
        "input": "win32-key" if sys.platform == "win32" else "x11-xtest",
        **capture_tags(root),
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    trace = Trace(root)
    try:
        async with (
            isolated(root, seed) as adapter,
            Feed(adapter.device, trace).record(root / "screen.mp4") as feed,
        ):
            levels = await solve(adapter, trace, planner, feed)
            await asyncio.sleep(0.2)
        trace.emit("closed")
    finally:
        trace.close()
    receipt = json.loads((root / "receipt.json").read_text())
    stats = report(root)
    result = {
        "passed": receipt["hits"] == 6 and sum(c[-1] for c in receipt["clicks"]) == 6,
        "levels": levels,
        "attempts": len(receipt["clicks"]),
        "elapsed_ms": round(trace.now(), 2),
    }
    result["metrics"] = stats
    result["passed"] &= stats["stale_dispatches"] == 0 and stats["dispatches"] == len(
        receipt["clicks"]
    )
    (root / "verdict.json").write_text(json.dumps(result, indent=2))
    if not result["passed"]:
        raise RuntimeError(result)
    print(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--local-model", help="Local OpenAI-compatible model ID for L3")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with batch_dir(BASE, "beacon", args.collect) as root:
        planner = (
            local_planner(args.local_model, args.port) if args.local_model else shape
        )
        asyncio.run(run(root, args.seed, planner))
