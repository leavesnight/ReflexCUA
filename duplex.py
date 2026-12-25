"""Collect one isolated, two-speaker correction and verify its physical result."""

import argparse
import asyncio
import os
import platform
from pathlib import Path

from playwright.async_api import async_playwright

from core.action_chunk import Slice
from core.episode import reset
from inference.action_dsl import bind
from realtime.asr import ChineseCTC
from realtime.dialogue import SCRIPTS, Dialogue
from recorder.batches import batch_dir
from recorder.duplex_media import record
from recorder.evidence import require
from tasks.quote.verify import verify as verify_quote

BASE = Path(__file__).resolve().parent


async def quote(browser, root, dialogue):
    async with reset(
        browser,
        root,
        "quote",
        case="change",
        video=False,
        viewport={"width": 1920, "height": 1080},
        capture_profile="duplex/1",
        speech_source="digital_wav",
        audio_tracks=["user", "agent"],
    ) as (session, page, downloads):
        ex = session.ex

        async def act(op, value):
            result = await session.step(bind(Slice(0, op, value), ex.plan, ex.frame))
            require(
                result["status"] == "ACK" and result["executed_count"] == 1,
                "input stopped",
            )
            await asyncio.sleep(0.36)
            await ex.observe()

        # Fixed coordinates on the enlarged test surface. Only input and screenshots.
        a, b, submit = (597, 328), (597, 444), (500, 601)
        async with record(session, root, dialogue):
            await act("click", a)
            await act("type", "90")
            await act("click", b)
            await act("type", "180")
            old = ex.plan
            await dialogue.correct(bind(Slice(900, "click", submit), old, ex.frame))
            require(not downloads and not ex.held, "premature export or held input")
            await session.resume()
            stale = await session.step(bind(Slice(0, "click", submit), old, ex.frame))
            require(stale["status"] == "STALE_PLAN", "stale click accepted")
            async with asyncio.TaskGroup() as group:
                group.create_task(dialogue.say("confirm"))
                await act("click", a)
                await act("hotkey", "Control+a")
                await act("type", "85")
            async with page.expect_download(timeout=5000) as receipt:
                await act("click", submit)
            await (await receipt.value).save_as(root / "artifacts" / "quote.csv")
            require(len(downloads) == 1, "incorrect export count")
    return verify_quote(root, True)


async def capture(
    root, task, *, engine, fixtures, blender=None, case="after", correction=None
):
    dialogue = Dialogue(fixtures, task, engine, correction)
    if task == "quote":
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                outcome = await quote(browser, root, dialogue)
            finally:
                await browser.close()
    else:
        from blender_color import run

        outcome = await run(root, blender, case, pace=0.20, dialogue=dialogue)
    require(outcome["passed"], "task validation failed")
    return outcome


def main():
    from recorder.trajectory import publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=tuple(SCRIPTS), required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--asr", type=Path, required=True)
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--case", choices=("before", "after"), default="after")
    parser.add_argument(
        "--correction-wav",
        type=Path,
        help="Record this authorized Mandarin correction and its transcript in place of the synthetic interruption",
    )
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    if args.task == "blender_color" and (
        not args.blender or platform.system() != "Linux"
    ):
        parser.error("blender_color requires --blender on Linux")
    if args.task == "quote" and (args.blender or args.case != "after"):
        parser.error("--case and --blender only apply to blender_color")
    with batch_dir(BASE, "duplex_" + args.task, args.collect) as batch:
        root = batch / (args.case if args.task == "blender_color" else "change")
        asyncio.run(
            capture(
                root,
                args.task,
                engine=ChineseCTC(args.asr),
                fixtures=args.fixtures,
                blender=args.blender,
                case=args.case,
                correction=args.correction_wav,
            )
        )
        publish(root)


if __name__ == "__main__":
    main()
