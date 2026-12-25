"""Run a live, one-command-per-screenshot TodoMVC experiment through Bridge."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import platform
import sys
import tempfile
from pathlib import Path
from time import perf_counter

import httpx
from playwright.async_api import async_playwright

from adapters.browser import SIZE
from bridge import Bridge
from core.executor import Executor
from core.session import Session
from inference.screens import INSTRUCTIONS, Loopback, Terminal, notice, pipe
from recorder.batches import batch_dir
from recorder.input_stream import Trace
from tasks.todo.app import REF, TodoBrowser, application, policy, receipt, scenario
from tasks.todo.verify import verify

BASE = Path(__file__).resolve().parent
LIMIT = 18


async def decide(bridge, choose, goal, log):
    history = []
    for _ in range(LIMIT):
        view = bridge.observation()
        request = notice(goal, bridge.session.ex.policy.texts, view, history)
        start = perf_counter()
        try:
            cmd = await choose(request)
            took = (perf_counter() - start) * 1000
            if type(cmd) is not dict or set(cmd) != {"dsl"}:
                raise ValueError("expected one visual DSL envelope")
            # Bridge checks the plan, frame, sequence and entire command before input.
            ids = {k: view[k] for k in ("plan_id", "frame_id", "next_sequence")}
            image = base64.b64decode(view["png_base64"], validate=True)
            log.emit(
                "decision_received",
                **ids,
                inference_ms=round(took, 3),
                image_sha256=hashlib.sha256(image).hexdigest(),
            )
            result = await bridge.request(cmd)
        except (
            EOFError,
            ValueError,
            PermissionError,
            httpx.HTTPError,
            TimeoutError,
        ) as exc:
            log.emit("candidate_rejected", reason=type(exc).__name__)
            return "rejected"
        line = cmd["dsl"]["line"].removesuffix("\n")
        if result.get("status") == "VERIFY_REQUIRED":
            return "end"
        if result.get("status") != "ACK" or result.get("executed_count") != 1:
            return "unconfirmed"
        history.append(line)
        if (
            len(history) >= 3
            and len(set(history[-3:])) == 1
            and not line.startswith("W ")
        ):
            return "repeated_command"
    return "budget"


async def run(browser, root, seed, choose, *, driver, model=None):
    turns = scenario(seed)
    (root / "frames").mkdir(parents=True)
    meta = {
        "task": "todo",
        "mode": "fixture",
        "source": "agent",
        "revision": REF,
        "platform": platform.system(),
        "browser": browser.version,
        "seed": seed,
        "driver": driver,
        "model": model,
        "turn_limit": LIMIT,
        "instructions": INSTRUCTIONS,
        **SIZE,
    }
    (root / "manifest.json").write_text(json.dumps(meta, indent=2), "utf8")
    records = []
    with application() as url:
        ctx = await browser.new_context(
            viewport=SIZE, offline=True, service_workers="block", accept_downloads=False
        )
        log = Trace(root)
        try:
            page = await ctx.new_page()
            await page.goto(url)
            adapter = TodoBrowser(page, root, expected_url=url, trace=log)
            session = Session(Executor(adapter, log, policy=policy(seed)))
            bridge = Bridge(session, root, agent_only=True)
            try:
                await session.ex.observe()
                for index, turn in enumerate(turns):
                    log.emit(
                        "goal",
                        goal=turn["goal"],
                        plan_id=session.ex.plan,
                        frame_id=session.ex.frame,
                    )
                    reason = await decide(bridge, choose, turn["goal"], log)
                    # Revoke the plan before any verifier reads the visible controls.
                    await session.interrupt("goal boundary", "script_text")
                    record = {
                        "reason": reason,
                        "frame_id": session.ex.frame,
                        "result": await receipt(session, page),
                    }
                    records.append(record)
                    log.emit("checkpoint", **record)
                    if reason != "end" or index == len(turns) - 1:
                        break
                    await session.resume()
            finally:
                await session.close()
        finally:
            log.close()
            await ctx.close()
    (root / "receipts.json").write_text(json.dumps(records, indent=2), "utf8")
    result = verify(root)
    (root / "verdict.json").write_text(json.dumps(result, indent=2), "utf8")
    return result


async def main(args, root):
    with tempfile.TemporaryDirectory(prefix="reflex-frames-") as tmp:
        if args.driver == "local":
            choose = Loopback(args.model, args.port)
        elif args.driver == "terminal":
            choose = Terminal(tmp)
            print(INSTRUCTIONS, flush=True)
        else:
            choose = pipe
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                return await run(
                    browser,
                    root,
                    args.seed,
                    choose,
                    driver=args.driver,
                    model=args.model,
                )
            finally:
                await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--driver", choices=("terminal", "pipe", "local"), required=True
    )
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--model")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    if (args.driver == "local") != bool(args.model):
        parser.error("--model required only for --driver local")
    with batch_dir(
        BASE, "todo_" + args.driver, args.collect, output=sys.stderr
    ) as batch:
        verdict = asyncio.run(main(args, batch))
        print(json.dumps({"verdict": verdict}), flush=True)
        if not verdict["passed"]:
            # A failed debug run cannot displace the previous successful one.
            # --collect keeps an explicit failed attempt for analysis.
            sys.exit(1)
