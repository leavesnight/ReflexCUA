import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from playwright.async_api import async_playwright

from core.action_chunk import Slice
from core.episode import reset
from recorder.batches import batch_dir
from tasks.quote.verify import verify

BASE = Path(__file__).resolve().parent


async def quote(session, page, case, root, pace=0):
    ex = session.ex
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
    async with reset(browser, root, "quote", case=case, pace=pace) as (
        session,
        page,
        _,
    ):
        await quote(session, page, case, root, pace)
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
