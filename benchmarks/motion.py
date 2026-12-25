"""Measure a common canvas gesture under different action chunk horizons."""

import argparse
import asyncio
import json
import os
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from collect import collect, replay


async def measure(n):
    horizons = [0, 100, 200, 500]
    trials = {k: [] for k in horizons}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                source = await collect(browser, root / "input", human=False)
                if not source["passed"] or source["events"] != 10:
                    raise RuntimeError("incomplete baseline gesture")
                for i in range(n):
                    order = (
                        horizons[i % len(horizons) :] + horizons[: i % len(horizons)]
                    )
                    for h in order:
                        try:
                            r = await replay(
                                browser, root / "input", root / f"{i}-{h}", horizon_ms=h
                            )
                        except (ValueError, RuntimeError) as exc:
                            r = {"passed": False, "error": str(exc)}
                        trials[h].append(r)
            finally:
                await browser.close()
    summary = []
    for h, checks in trials.items():
        ok = [r for r in checks if r["passed"]]
        summary.append(
            {
                "horizon_ms": h,
                "passed": len(ok),
                "runs": n,
                "median_run_p95_ms": median(r["timing_p95_ms"] for r in ok)
                if ok
                else None,
                "max_axis_error_px": max(
                    (r["max_axis_error_px"] for r in ok), default=None
                ),
                "blocks": ok[0]["blocks"] if ok else None,
                "failures": [r["error"] for r in checks if not r["passed"]],
            }
        )
    return {
        "platform": platform.system(),
        "events": source["events"],
        "summary": summary,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=4)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("repeat must be positive")
    print(json.dumps(asyncio.run(measure(args.repeat)), indent=2))
