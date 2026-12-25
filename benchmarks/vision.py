"""Consecutive, unselected seeds for the local image-to-action model."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from statistics import median

from playwright.async_api import async_playwright

from inference.screens import Loopback
from recorder.evidence import load
from tasks.todo.app import scenario
from visual import run


def summarize(root, seed, outcome):
    records = load(root, "receipts.json")
    expected = scenario(seed)
    trials = outcome["turns"]
    order = [item[0] for item in expected[0]["items"]]
    return {
        "seed": seed,
        "passed": outcome["passed"],
        "initial_list_correct": [r[0] for r in records[0]["result"]["items"]] == order,
        "first_passed": trials[0]["passed"],
        "revision_seen": len(trials) == 2,
        "revision_passed": len(trials) == 2 and trials[1]["passed"],
        "actions": outcome["actions"],
        "median_decision_ms": outcome["median_decision_ms"],
        "reason": trials[-1]["reason"],
        "target_rows": [
            next(i for i, (_, done) in enumerate(t["items"], 1) if done)
            for t in expected
        ],
        "observed_rows": [
            [i for i, (_, done) in enumerate(r["result"]["items"], 1) if done]
            for r in records
        ],
        "initial_png_sha256": outcome["initial_png_sha256"],
    }


def summary(results):
    medians = [
        r["median_decision_ms"] for r in results if r["median_decision_ms"] is not None
    ]
    return {
        "attempts": len(results),
        **{
            k: sum(r[k] for r in results)
            for k in (
                "initial_list_correct",
                "first_passed",
                "revision_seen",
                "revision_passed",
                "passed",
            )
        },
        "revision_passed_after_correct_first": sum(
            r["revision_passed"] and r["first_passed"] for r in results
        ),
        "median_actions": median(r["actions"] for r in results),
        "median_of_run_medians_ms": round(median(medians), 2) if medians else None,
        "results": results,
    }


async def measure(model, port, start, count):
    if not 1 <= count <= 100 or not 0 <= start <= 2**31 - count:
        raise ValueError("invalid seed range or count")
    controller = Loopback(model, port)
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            for seed in range(start, start + count):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    result = await run(
                        browser, root, seed, controller, driver="local", model=model
                    )
                    results.append(summarize(root, seed, result))
        finally:
            await browser.close()
    return {"model": model, **summary(results)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, default=8)
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(measure(args.model, args.port, args.seed, args.count)), indent=2
        )
    )
