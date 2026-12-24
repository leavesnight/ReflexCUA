import argparse
import asyncio
import json
import platform
import subprocess
from pathlib import Path
from uuid import uuid4

import imageio_ffmpeg
from playwright.async_api import async_playwright

from adapters.browser import SIZE, Browser
from core.action_chunk import Slice
from core.executor import Executor
from recorder.input_stream import Trace
from tasks.quote.verify import verify

BASE = Path(__file__).resolve().parent


async def quote(ex, page, case, root):
    await ex.observe()

    async def act(op, value):
        if await ex.step(ex.plan, ex.frame, [Slice(0, op, value)]) != 1:
            raise RuntimeError("action rejected")

    # Fixed visual layout. No form selectors or script evaluation.
    await act("click", (625, 357))
    await act("type", "90")
    await act("click", (625, 482))
    await act("type", "180")
    if case != "normal":
        old = ex.plan
        await ex.interrupt("A 改八五折，其他不变")
        await ex.resume()
        if await ex.step(old, ex.frame, [Slice(0, "click", (500, 655))]):
            raise RuntimeError("old plan accepted")
        if case != "wrong":
            await act("click", (625, 357))
            await act("hotkey", "Control+a")
            await act("type", "85")
    async with page.expect_download(timeout=3500) as receipt:
        await act("click", (500, 655))
    download = await receipt.value
    await download.save_as(root / "artifacts/quote.csv")
    await asyncio.sleep(0.15)


async def run(browser, case, batch):
    root = batch / (case + "-" + uuid4().hex[:10])
    (root / "artifacts").mkdir(parents=True)
    (root / "frames").mkdir()
    ctx = await browser.new_context(
        viewport=SIZE, record_video_dir=root, record_video_size=SIZE, offline=True
    )
    page = await ctx.new_page()
    trace = Trace(root)
    ex = Executor(Browser(page, root), trace)
    page.on(
        "download",
        lambda d: trace.emit("submit", plan_id=ex.plan, name=d.suggested_filename),
    )
    manifest = dict(
        episode_id=root.name,
        task="quote",
        case=case,
        platform=platform.system(),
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
        await page.goto((BASE / "tasks/quote/index.html").as_uri())
        trace.emit("reset", scope="fresh_context")
        await quote(ex, page, case, root)
    finally:
        try:
            await ex.release()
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


async def main(n):
    batch = BASE / "runs" / uuid4().hex[:10]
    print(batch, flush=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            results = [
                await run(browser, c, batch)
                for c in ["normal", "change"] * n + ["wrong"]
            ]
            (batch / "summary.json").write_text(
                json.dumps(results, indent=2), encoding="utf8"
            )
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("repeat must be positive")
    asyncio.run(main(args.repeat))
