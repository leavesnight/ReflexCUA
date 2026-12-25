import argparse
import asyncio
import json
import os
import platform
import subprocess
from pathlib import Path
from uuid import uuid4

import imageio_ffmpeg
from playwright.async_api import async_playwright

from adapters.browser import SIZE, Browser
from core.action_chunk import Slice
from core.executor import Executor
from core.session import Session
from recorder.batches import batch_dir
from recorder.input_stream import Trace
from tasks.quote.verify import verify

BASE = Path(__file__).resolve().parent


async def quote(session, page, case, root, pace=0):
    ex = session.ex
    await ex.observe()
    await asyncio.sleep(pace * 1.6)

    async def act(op, value):
        result = await session.step(
            {
                "plan_id": ex.plan,
                "frame_id": ex.frame,
                "actions": [{"at_ms": 0, "op": op, "value": value}],
            }
        )
        if result["executed_count"] != 1:
            raise RuntimeError("action rejected")
        await asyncio.sleep(pace)

    # Fixed visual layout. No form selectors or script evaluation.
    await act("click", (625, 357))
    await act("type", "90")
    await act("click", (625, 482))
    await act("type", "180")
    if case != "normal":
        old = ex.plan
        await session.interrupt("A 改八五折，其他不变")
        await asyncio.sleep(pace * 1.5)
        await session.resume()
        if await ex.step(old, ex.frame, [Slice(0, "click", (500, 655))]):
            raise RuntimeError("old plan accepted")
        await asyncio.sleep(pace * 1.7)
        if case != "wrong":
            await act("click", (625, 357))
            await act("hotkey", "Control+a")
            await act("type", "85")
    async with page.expect_download(timeout=3500) as receipt:
        await act("click", (500, 655))
    download = await receipt.value
    await download.save_as(root / "artifacts/quote.csv")
    await asyncio.sleep(0.15 + 2 * pace)


async def run(browser, case, batch, pace=0):
    root = batch / (case + "-" + uuid4().hex[:10])
    (root / "artifacts").mkdir(parents=True)
    (root / "frames").mkdir()
    ctx = await browser.new_context(
        viewport=SIZE, record_video_dir=root, record_video_size=SIZE, offline=True
    )
    page = await ctx.new_page()
    trace = Trace(root)
    url = (BASE / "tasks/quote/index.html").as_uri()
    ex = Executor(Browser(page, root, expected_url=url), trace)
    session = Session(ex)
    page.on(
        "download",
        lambda d: trace.emit("submit", plan_id=ex.plan, name=d.suggested_filename),
    )
    manifest = dict(
        episode_id=root.name,
        task="quote",
        case=case,
        platform=platform.system(),
        os_version=platform.platform(),
        pace=pace,
        adapter="chromium-headless",
        version=browser.version,
        clock="monotonic_ms",
        source="fixture",
        scale=1,
        seed=0,
        **SIZE,
    )
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    try:
        await page.goto(url)
        trace.emit("reset", scope="fresh_context")
        await quote(session, page, case, root, pace)
    finally:
        try:
            await session.close()
            await ctx.close()
        finally:
            trace.close()
    video = await page.video.path()
    await asyncio.to_thread(
        subprocess.run,
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            str(root / "screen.mp4"),
        ],
        check=True,
    )
    video.unlink()
    result = verify(root, case != "normal")
    print(root.name, result, flush=True)
    if result["reason"] != (["price mismatch"] if case == "wrong" else []):
        raise RuntimeError("unexpected verdict")
    return result


async def main(batch, n, showcase=False):
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            results = [
                await run(browser, c, batch, 0.85 if showcase else 0)
                for c in (
                    ["change"] if showcase else ["normal", "change"] * n + ["wrong"]
                )
            ]
            (batch / "summary.json").write_text(
                json.dumps(results, indent=2), encoding="utf8"
            )
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--collect", action="store_true", help="Keep a permanent batch")
    parser.add_argument("--showcase", action="store_true", help="Paced interrupt demo")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("repeat must be positive")
    with batch_dir(BASE, "quote", args.collect or args.showcase) as batch:
        asyncio.run(main(batch, args.repeat, args.showcase))
