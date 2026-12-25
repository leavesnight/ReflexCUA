"""Turn the design document's rename example into a repeatable GUI regression."""

import argparse
import asyncio
import json
import os
from pathlib import Path

from playwright.async_api import async_playwright

from core.action_chunk import Slice
from core.episode import reset
from core.router import Paused
from core.timing import History, Schedule
from policies.rename import Rename
from recorder.batches import batch_dir
from tasks.rename.verify import verify

CASES = (
    "recover",
    "shortcut",
    "direct",
    "timeout",
    "locked",
    "stop",
    "missing",
    "wait-stop",
)
BASE = Path(__file__).resolve().parent


async def stop_during_wait(session):
    ex = session.ex
    plan, frame = ex.plan, ex.frame
    hold = asyncio.create_task(ex.step(plan, frame, [Slice(800, "wait")]))
    await asyncio.sleep(0)
    queued = asyncio.create_task(ex.step(plan, frame, [Slice(0, "hotkey", "Enter")]))
    await asyncio.sleep(0.04)
    await session.interrupt("停")
    if await hold or await queued:
        raise RuntimeError("dispatch after stop")
    raise Paused("stopped during wait")


async def run(
    browser,
    root,
    case="recover",
    seed=42,
    *,
    speculate=True,
    delay_ms=0,
    pace=0,
    video=True,
    endpoint=None,
    history=None,
    capacity=True,
):
    if case not in CASES:
        raise ValueError("unknown scenario")
    target = "测试 01" if case in ("shortcut", "wait-stop") else "终稿"
    schedule = (
        speculate
        if isinstance(speculate, Schedule)
        else Schedule("parallel" if speculate else "serial")
    )
    if history is not None:
        history.bind(("rename/focus/1", browser.version, endpoint, delay_ms, pace))
        schedule = history.schedule(reversible=True, verified=True, capacity=capacity)
    async with reset(
        browser,
        root,
        "rename",
        seed=seed,
        case=case,
        target=target,
        video=video,
        backend="loopback-sse" if endpoint else "pixel",
        speculate=schedule.mode != "serial",
        schedule=schedule.mode,
        launch_delay_ms=schedule.delay_ms,
        delay_ms=delay_ms,
        pace=pace,
    ) as (session, page, downloads):
        trace = session.ex.log

        async def control(stage, session):
            if case == "stop" and stage == "rollback":
                await session.interrupt("停止")

        agent = Rename(
            session,
            root,
            delay_ms=delay_ms,
            pace=pace,
            before=control,
            endpoint=endpoint,
        )
        await asyncio.sleep(pace)
        trace.emit("begin")
        try:
            await agent.focus(schedule)
            await agent.fill(target)
            if case == "wait-stop":
                await stop_during_wait(session)
            async with page.expect_download(timeout=3000) as download:
                await agent.save()
            await (await download.value).save_as(root / "artifacts" / "receipt.json")
        except (Paused, TimeoutError) as exc:
            if not session.ex.stop.is_set():
                await session.interrupt("check state", "system")
            trace.emit("suspended", reason=str(exc))
            await session.ex.observe()
        await asyncio.sleep(0.1 + pace)
        trace.emit("final", submissions=len(downloads), held=sorted(session.ex.held))
    verdict = verify(root)
    if history is not None:
        history.feedback(
            [
                json.loads(line)
                for line in (root / "events.jsonl").read_text("utf8").splitlines()
            ],
            verified=verdict["task_success"] and verdict["passed"],
        )
    return verdict


async def main(batch, args):
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            results = []
            history = History() if args.schedule == "auto" and not args.serial else None
            for case in CASES if args.case == "all" else [args.case]:
                result = await run(
                    browser,
                    batch / case,
                    case,
                    args.seed,
                    speculate=Schedule(
                        "serial"
                        if args.serial or history is not None
                        else args.schedule
                    ),
                    history=history,
                    delay_ms=args.delay_ms,
                    pace=0.85 if args.showcase else 0,
                    endpoint=(args.local_model, args.port)
                    if args.local_model
                    else None,
                )
                print(result, flush=True)
                results.append(result)
            (batch / "summary.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
            )
            if not all(row["passed"] for row in results):
                raise RuntimeError("unexpected rename verdict")
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=(*CASES, "all"), default="recover")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--collect", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--serial", action="store_true")
    group.add_argument(
        "--schedule",
        choices=("serial", "after_miss", "parallel", "auto"),
        default="auto",
    )
    parser.add_argument(
        "--local-model", help="OpenAI-compatible loopback streaming model ID"
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--delay-ms", type=int, default=0, help="Simulated L3 latency")
    parser.add_argument("--showcase", action="store_true")
    args = parser.parse_args()
    if args.local_model and args.delay_ms:
        parser.error("choose a real endpoint or simulated delay")
    if not 0 <= args.delay_ms <= 3500:
        parser.error("delay must be 0-3500 ms")
    with batch_dir(BASE, "rename", args.collect) as batch:
        asyncio.run(main(batch, args))
