"""Rotate three schedules over the same offline UI layouts and simulated delay."""

import argparse
import asyncio
import json
import os
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from benchmarks.report import metrics
from core.timing import Schedule
from rename import run

MODES = ("serial", "after_miss", "parallel")


def timing(root, result):
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    def one(kind, key):
        return round(of(kind)[0][key], 3) if of(kind) else None

    m = metrics(rows)
    return {
        "focus_ms": result["focus_ms"],
        "task_ms": round(
            one("final", "timestamp_ms") - one("begin", "timestamp_ms"), 3
        ),
        "low_ms": one("fallback_needed", "low_ms"),
        "wait_ms": one("fallback_ready", "wait_ms"),
        "preplanned": result["preplanned"],
        "reused": result["reused"],
        "l3_requests": sum(r["level"] == 3 for r in of("plan_start")),
        "discarded_ms": round(
            sum(r["elapsed_ms"] for r in of("preplan_cost") if r["discarded"]), 2
        ),
        "stale": m["stale_dispatches"],
        "submissions": result["commits"],
    }


def summarize(samples):
    def times(k):
        values = sorted(s[k] for s in samples if s[k] is not None)
        if not values:
            return None
        return {
            "median": round(median(values), 2),
            "p95": round(values[(95 * len(values) - 1) // 100], 2),
        }

    n = sum(s["preplanned"] for s in samples)
    return {
        **{k: times(k) for k in ("low_ms", "wait_ms", "focus_ms", "task_ms")},
        "drafts": n,
        "adopted": sum(s["reused"] for s in samples),
        "l3_requests": sum(s["l3_requests"] for s in samples),
        "discarded_ms": round(sum(s["discarded_ms"] for s in samples), 2),
        "stale": sum(s["stale"] for s in samples),
    }


async def compare(n, delay, case="recover"):
    with TemporaryDirectory() as tmp:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            pairs = []
            try:
                for i in range(-1, n):
                    row = {"seed": i + 1}
                    # Warm all modes, then rotate order for each matched seed.
                    k = i % 3
                    for mode in MODES[k:] + MODES[:k]:
                        target = Path(tmp) / f"episode-{i}-{mode}"
                        result = await run(
                            browser,
                            target,
                            case=case,
                            seed=i + 1,
                            speculate=Schedule(mode),
                            delay_ms=delay,
                            video=False,
                        )
                        row[mode] = timing(target, result)
                        if (
                            not result["task_success"]
                            or row[mode]["stale"]
                            or result["commits"] != 1
                        ):
                            raise RuntimeError(result)
                    if i >= 0:
                        pairs.append(row)
            finally:
                await browser.close()
    return {
        "platform": platform.system(),
        "task": "rename",
        "case": case,
        "simulated_l3_delay_ms": delay,
        "paired_runs": n,
        "schedules": {mode: summarize([r[mode] for r in pairs]) for mode in MODES},
        "paired_saving_median_ms": {
            mode: round(
                median(r["serial"]["focus_ms"] - r[mode]["focus_ms"] for r in pairs), 2
            )
            for mode in MODES[1:]
        },
        "pairs": pairs,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=6)
    parser.add_argument("--delay-ms", type=int, default=600)
    parser.add_argument(
        "--case", choices=("recover", "direct", "shortcut"), default="recover"
    )
    args = parser.parse_args()
    if args.repeat < 1 or not 0 <= args.delay_ms <= 3500:
        parser.error("positive repeat and latency of 0-3500 ms required")
    print(
        json.dumps(
            asyncio.run(compare(args.repeat, args.delay_ms, args.case)), indent=2
        )
    )
