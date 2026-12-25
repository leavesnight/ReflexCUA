"""Record only the local demonstration canvas. No global hooks, audio or model."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from core.action_chunk import Slice
from core.episode import reset
from recorder.batches import batch_dir
from recorder.demonstration import export, validate_rows
from recorder.evidence import asset, load, require
from recorder.replay import canvas_origin, compare, compile_gesture

BASE = Path(__file__).resolve().parent


async def exercise(ex):
    async def send(*actions):
        if await ex.step(ex.plan, ex.frame, actions, late_ms=150) != len(actions):
            raise RuntimeError("exercise interrupted")

    await send(Slice(0, "click", (852, 835)))
    await send(Slice(0, "move", (260, 450)))
    await send(
        Slice(0, "down", "left"),
        Slice(50, "keydown", "w"),
        Slice(80, "keydown", "d"),
        Slice(115, "move", (360, 400)),
        Slice(160, "move", (340, 420)),
        Slice(190, "keyup", "d"),
        Slice(240, "wheel", (0, 72)),
        Slice(320, "move", (600, 380)),
        Slice(390, "keyup", "w"),
        Slice(440, "up", "left"),
    )
    await send(Slice(0, "click", (160, 835)))


async def collect(browser, root, *, human):
    source = "human" if human else "agent"
    async with reset(
        browser,
        root,
        "motion",
        case="demonstrate",
        source=source,
        provenance="operator_declared" if human else "self_test",
        capture_scope="offline_canvas",
        input_clock="pointerdown_ms",
    ) as (session, page, downloads):
        if human:
            print(
                "请在练习页点击开始示范，拖动时可使用 WASD 和滚轮。先松开按键再松开鼠标，最后点击结束并导出。",
                flush=True,
            )
            receipt = await page.wait_for_event("download", timeout=600000)
        else:
            async with page.expect_download(timeout=4000) as event:
                await exercise(session.ex)
            receipt = await event.value
        session.ex.adapter.guard()
        if len(downloads) != 1 or receipt.suggested_filename != "motion.jsonl":
            raise RuntimeError("unexpected export")
        await receipt.save_as(root / "motion.jsonl")
        await session.ex.observe()
    return export(root, source=source)


async def replay(browser, demo, root, *, horizon_ms=500):
    meta = load(demo, "manifest.json")
    require(
        meta["task"] == "motion"
        and meta["case"] == "demonstrate"
        and meta["source"] in ("agent", "human")
        and load(demo, "verdict.json")["passed"] is True,
        "unsupported or incomplete demonstration",
    )
    source = asset(demo, "motion.jsonl")
    require(source.stat().st_size <= 32 * 1024 * 1024, "input too large")
    rows = [json.loads(line) for line in source.read_text("utf8").splitlines()]
    async with reset(
        browser, root, "motion", case="gesture-replay", source="replay", video=False
    ) as (session, page, _):
        ex = session.ex
        with Image.open(root / "frames/0001.png") as im:
            origin = canvas_origin(im)
        start, plans = compile_gesture(
            rows, origin, source=meta["source"], horizon_ms=horizon_ms
        )
        if not await ex.step(1, 1, [Slice(0, "move", start)]):
            raise RuntimeError("positioning failed")
        begin = ex.log.now()
        for base, block in plans:
            offset = base + begin - ex.log.now()
            while offset + block[-1].at_ms > 1000:
                if ex.stop.is_set():
                    raise RuntimeError("interrupted between blocks")
                await asyncio.sleep(min(0.2, (offset + block[-1].at_ms - 990) / 1000))
                offset = base + begin - ex.log.now()
            if offset + block[0].at_ms < -150:
                raise RuntimeError("replay behind schedule")
            adjusted = [Slice(max(0, s.at_ms + offset), s.op, s.value) for s in block]
            if await ex.step(ex.plan, ex.frame, adjusted, late_ms=150) != len(block):
                raise RuntimeError("incomplete replay")
        require(not ex.held, "held input remains")
        async with page.expect_download(timeout=4000) as event:
            await ex.step(
                ex.plan, ex.frame, [Slice(0, "click", (165, 836))], purpose="export"
            )
        await (await event.value).save_as(root / "motion.jsonl")
    actual = [
        json.loads(line)
        for line in (root / "motion.jsonl").read_text("utf8").splitlines()
    ]
    validate_rows(actual)
    result = compare(rows, actual)
    result.update(blocks=len(plans), horizon_ms=horizon_ms)
    require(result["passed"], "trajectory differs")
    return result


async def main(root, human, replay_path=None, window=500):
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.getenv("REFLEX_CHROME"), headless=not human
        )
        try:
            if replay_path:
                result = await replay(browser, replay_path, root, horizon_ms=window)
            else:
                result = await collect(browser, root, human=human)
                if not human:
                    result["replay"] = await replay(
                        browser, root, root / "check", horizon_ms=window
                    )
            print(result, flush=True)
            if not result["passed"]:
                raise RuntimeError("incomplete demonstration")
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--window-ms",
        type=int,
        default=500,
        help="Offline replay window only, 0 for single steps",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--replay", type=Path, help="Offline check of a single complete drag"
    )
    mode.add_argument(
        "--human",
        action="store_true",
        help="Open the offline canvas and record this page only",
    )
    mode.add_argument(
        "--self-test",
        action="store_true",
        help="Run in a temporary headless page, source=agent",
    )
    args = parser.parse_args()
    if args.human:
        with batch_dir(BASE, "demonstrations", collect=True) as root:
            asyncio.run(main(root, True))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(main(Path(tmp), False, args.replay, args.window_ms))
