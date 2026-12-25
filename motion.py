import argparse
import asyncio
import json
import os
from pathlib import Path

from playwright.async_api import async_playwright

from adapters.browser import SIZE, Browser
from core.action_chunk import Slice
from core.executor import Executor
from recorder.batches import batch_dir
from recorder.chunk_export import export, replay
from recorder.input_stream import Trace
from recorder.windows import windows

BASE = Path(__file__).resolve().parent


async def drag(browser, root, actions, interrupt):
    root.mkdir(parents=True)
    (root / "frames").mkdir()
    page = await browser.new_page(viewport=SIZE, offline=True)
    trace = Trace(root)
    url = (BASE / "tasks/motion/index.html").as_uri()
    ex = Executor(Browser(page, root, expected_url=url), trace)
    try:
        await page.goto(url)
        await ex.observe()
        await ex.step(1, 1, [Slice(0, "move", (200, 450))])
        task = asyncio.create_task(ex.step(1, ex.frame, actions))
        if interrupt:
            await asyncio.sleep(0.080)
            await ex.interrupt("停止拖动")
        count = await task
        if ex.held:
            await ex.release()
        await ex.observe()
        # Independent evidence from the task's pointer events, outside the agent trace.
        if ex.stop.is_set():
            await ex.resume()
        async with page.expect_download(timeout=3000) as receipt:
            if await ex.step(ex.plan, ex.frame, [Slice(0, "click", (165, 836))]) != 1:
                raise RuntimeError("export rejected")
        await (await receipt.value).save_as(root / "motion.jsonl")
    finally:
        await ex.release()
        await page.close()
        trace.close()
    # Exclude the test harness's final export click from training labels.
    chunks = list(export(root / "events.jsonl"))[:-1]
    (root / "chunks.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in chunks), encoding="utf8"
    )
    rows = [json.loads(l) for l in (root / "motion.jsonl").read_text().splitlines()]
    (root / "pointer-windows.jsonl").write_text(
        "".join(json.dumps(w) + "\n" for w in windows(rows, source="agent")),
        encoding="utf8",
    )
    if rows[0]["op"] != "down" or rows[-1]["op"] != "up" or rows[-1]["buttons"] != 0:
        raise RuntimeError("button was not released")
    print(root.name, count, chunks[-1]["mask"], rows[-1]["x"])
    return chunks[-1], [(r["op"], r.get("x"), r.get("y")) for r in rows]


async def main(root):
    block = [
        Slice(0, "down", "left"),
        *[Slice(i * 200 / 6, "move", (200 + i * 110, 450)) for i in range(1, 5)],
        Slice(1000 / 6, "up", "left"),
    ]
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            chunk, path = await drag(browser, root / "stop", block, True)
            if chunk["stop_reason"] != "interrupt" or not 0 < sum(chunk["mask"]) < 6:
                raise RuntimeError("interrupt missed")
            _, path2 = await drag(browser, root / "replay", replay(chunk), False)
            if path != path2:
                raise RuntimeError("path mismatch")
            complete, _ = await drag(browser, root / "full", block, False)
            if sum(complete["mask"]) != 6:
                raise RuntimeError("missed deadline")
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true", help="Keep a permanent batch")
    args = parser.parse_args()
    with batch_dir(BASE, "motion", args.collect) as root:
        asyncio.run(main(root))
