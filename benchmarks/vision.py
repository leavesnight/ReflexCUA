"""Consecutive, unselected seeds for the local image-to-action model."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from statistics import median

from playwright.async_api import async_playwright

from inference.forms import FormReader
from inference.screens import INSTRUCTIONS, Loopback, Terminal, pipe
from recorder.evidence import load
from tasks.todo.app import assess, scenario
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
        "first_state_correct": assess(records[0]["result"], expected[0]),
        "first_passed": trials[0]["passed"],
        "revision_seen": len(trials) == 2,
        "revision_state_correct": len(records) == 2
        and assess(records[1]["result"], expected[1]),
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
                "first_state_correct",
                "first_passed",
                "revision_seen",
                "revision_state_correct",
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


def review_counts(root):
    events = [
        json.loads(s) for s in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    decisions = {
        e["frame_id"]
        for e in events
        if e["type"] == "decision_received" and e.get("reviewer")
    }
    actions = [e for e in events if e["type"] == "dispatch"]
    reviewed = sum(e["frame_id"] in decisions for e in actions)
    return {
        "reviewer_decisions": len(decisions),
        "reviewer_actions": reviewed,
        "local_actions": len(actions) - reviewed,
        "end_reviews": sum(e.get("trigger") == "end" for e in events),
        "repeat_reviews": sum(e.get("trigger") == "repeat" for e in events),
    }


async def measure(model, port, start, count, *, grammar=False, form=False, review=None):
    if not 1 <= count <= 100 or not 0 <= start <= 2**31 - count:
        raise ValueError("invalid seed range or count")
    cls = FormReader if form else Loopback
    if review not in (None, "terminal", "pipe"):
        raise ValueError("unknown reviewer")
    if review == "terminal":
        print(INSTRUCTIONS, flush=True)
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            for seed in range(start, start + count):
                controller = cls(model, port, grammar=grammar)
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    reviewer = None
                    if review == "terminal":
                        reviewer = Terminal(root)
                    elif review == "pipe":
                        reviewer = pipe
                    result = await run(
                        browser,
                        root,
                        seed,
                        controller,
                        driver="local",
                        model=model,
                        reviewer=reviewer,
                    )
                    results.append(
                        {
                            **summarize(root, seed, result),
                            "rereads": getattr(controller, "readings", 0),
                            **review_counts(root),
                        }
                    )
        finally:
            await browser.close()
    return {
        "model": model,
        "decoding": "gbnf" if grammar else "plain",
        "presentation": "form" if form else "direct",
        "reviewer": review,
        **{
            key: sum(r[key] for r in results)
            for key in (
                "local_actions",
                "reviewer_actions",
                "reviewer_decisions",
                "end_reviews",
                "repeat_reviews",
            )
        },
        "rereads": sum(r["rereads"] for r in results),
        **summary(results),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument(
        "--form", action="store_true", help="Use the optional form reader"
    )
    parser.add_argument(
        "--grammar", action="store_true", help="Request llama.cpp GBNF decoding"
    )
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--review", choices=("terminal", "pipe"))
    parser.add_argument(
        "--report", type=Path, help="Write a new JSON report instead of printing it"
    )
    args = parser.parse_args()
    if args.review and args.report is None:
        parser.error(
            "use --report with --review to keep the controller channel separate"
        )
    if args.report is not None and (
        args.report.exists() or not args.report.parent.is_dir()
    ):
        parser.error("choose a new file in an existing directory")
    data = json.dumps(
        asyncio.run(
            measure(
                args.model,
                args.port,
                args.seed,
                args.count,
                grammar=args.grammar,
                form=args.form,
                review=args.review,
            )
        ),
        indent=2,
    )
    if args.report is None:
        print(data)
    else:
        with args.report.open("x", encoding="utf8") as f:
            f.write(data + "\n")
