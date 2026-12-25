"""Collect only the isolated quote task. No fallback to unconfined execution."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from playwright.async_api import async_playwright

from adapters.audited_linux import PROFILE, compiled_actor, expected, policy_hash
from core.episode import reset
from inference.action_dsl import bind
from recorder.batches import batch_dir
from recorder.dataset import publish_audited
from recorder.evidence import require
from tasks.quote.verify import verify

BASE = Path(__file__).resolve().parent


async def run(browser, actor, root, case, blocked):
    identity = uuid4().hex
    policy = policy_hash()
    async with reset(
        browser,
        root,
        "quote",
        case=case,
        mode="gui_only",
        episode_id=identity,
        policy_hash=policy,
        profile=PROFILE,
        binary_sha256=actor.binary,
    ) as (session, page, downloads):
        ex = session.ex
        ex.log.emit("audit_probe", policy_hash=policy, blocked=blocked)
        try:
            transitions = expected(case)
            for accepted in range(len(transitions)):
                if accepted == 4 and case == "change":
                    await session.interrupt("A 改八五折，其他不变")
                    await session.resume()
                plan, frame = ex.plan, ex.frame
                path = root / f"frames/{frame:04}.png"
                candidate, proof = await asyncio.to_thread(
                    actor.decide, path, case, accepted
                )
                require(
                    policy == policy_hash()
                    and not downloads
                    and ex.frame == frame
                    and ex.plan == plan
                    and not ex.stop.is_set(),
                    "policy context changed",
                )
                ex.log.emit(
                    "policy_audit",
                    episode_id=identity,
                    policy_hash=policy,
                    plan_id=plan,
                    frame_id=frame,
                    accepted=accepted,
                    proof=proof,
                )
                request = bind(candidate, plan, frame)
                if accepted == len(transitions) - 1:
                    async with page.expect_download(timeout=3500) as download:
                        receipt = await session.step(request)
                    await (await download.value).save_as(root / "artifacts/quote.csv")
                else:
                    receipt = await session.step(request)
                require(
                    receipt["status"] == "ACK" and receipt["executed_count"] == 1,
                    "unconfirmed input",
                )
            require(len(downloads) == 1, "invalid submit count")
        except BaseException:
            ex.log.emit("audit_failure")
            await session.interrupt("audit or task failed", "system")
            raise
    verdict = verify(root, case == "change")
    require(verdict["passed"], "quote failed independent verification")
    return verdict


async def collect(batch, repeat):
    require(type(repeat) is int and 1 <= repeat <= 100, "repeat must be 1-100")
    with compiled_actor() as actor:
        blocked = await asyncio.to_thread(actor.preflight)
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                roots = []
                for i in range(repeat):
                    for case in ("normal", "change"):
                        root = batch / f"{i:03}-{case}"
                        await run(browser, actor, root, case, blocked)
                        roots.append(root)
            finally:
                await browser.close()
        summary = await asyncio.to_thread(publish_audited, roots, batch / "labels.zip")
        return {**summary, "blocked": blocked}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    with batch_dir(BASE, "gui_only", args.collect) as batch:
        result = asyncio.run(collect(batch, args.repeat))
    print(json.dumps(result, indent=2))
