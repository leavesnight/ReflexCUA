"""Compare matched serial/parallel GUI trials. No model weights or network needed."""

import argparse
import asyncio
import json
import os
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from rename import run


async def compare(n, delay):
    with TemporaryDirectory() as tmp:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            pairs = []
            try:
                for i in range(-1, n):
                    row = {"seed": i + 1}
                    # Alternate order. The first pair warms up both paths.
                    for parallel in [False, True] if i % 2 else [True, False]:
                        target = Path(tmp) / f"episode-{i}-{parallel}"
                        result = await run(
                            browser,
                            target,
                            seed=i + 1,
                            speculate=parallel,
                            delay_ms=delay,
                            video=False,
                        )
                        if not result["task_success"] or result["reused"] != parallel:
                            raise RuntimeError(result)
                        row["parallel_ms" if parallel else "serial_ms"] = result[
                            "focus_ms"
                        ]
                    if i >= 0:
                        pairs.append(row)
            finally:
                await browser.close()
    return {
        "platform": platform.system(),
        "task": "rename",
        "case": "recover",
        "metric": "begin_to_handback_ms",
        "simulated_l3_delay_ms": delay,
        "paired_runs": n,
        "serial_median_ms": median(r["serial_ms"] for r in pairs),
        "parallel_median_ms": median(r["parallel_ms"] for r in pairs),
        "paired_saving_median_ms": round(
            median(r["serial_ms"] - r["parallel_ms"] for r in pairs), 2
        ),
        "pairs": pairs,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--delay-ms", type=int, default=600)
    args = parser.parse_args()
    if args.repeat < 1 or not 0 <= args.delay_ms <= 3500:
        parser.error("positive repeat and latency of 0-3500 ms required")
    print(json.dumps(asyncio.run(compare(args.repeat, args.delay_ms)), indent=2))
