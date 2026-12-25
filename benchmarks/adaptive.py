"""Exercise history-driven L3 launch and retreat on actual offline pages."""

import asyncio
import json
import os
import platform
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from core.timing import History
from rename import run


async def compare():
    rows = []
    history = History(window=6)
    with TemporaryDirectory() as temp:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                for i, case in enumerate(["recover"] * 6 + ["shortcut"] * 6):
                    verdict = await run(
                        browser,
                        Path(temp) / str(i),
                        case,
                        i + 17,
                        delay_ms=600,
                        video=False,
                        history=history,
                    )
                    if not verdict["task_success"] or verdict["commits"] != 1:
                        raise RuntimeError(verdict)
                    rows.append(
                        {
                            k: verdict[k]
                            for k in (
                                "case",
                                "schedule",
                                "launch_delay_ms",
                                "l3_requests",
                                "reused",
                                "focus_ms",
                            )
                        }
                    )
            finally:
                await browser.close()
    expected = ["serial"] * 5 + ["parallel"] * 4 + ["after_miss"] * 2 + ["serial"]
    if (
        [r["schedule"] for r in rows] != expected
        or not rows[5]["reused"]
        or any(r["l3_requests"] for r in rows[-3:])
    ):
        raise RuntimeError("unexpected adaptation")
    return {
        "platform": platform.system(),
        "window": 6,
        "verified": len(rows),
        "trials": rows,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(compare()), indent=2))
