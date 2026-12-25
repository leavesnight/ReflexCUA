"""Trusted lifecycle for a single, offline task page."""

import asyncio
import json
import platform
import subprocess
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import imageio_ffmpeg

from adapters.browser import SIZE, Browser
from core.action_chunk import CANVAS, QUOTE, RENAME
from core.executor import Executor
from core.session import Session
from recorder.batches import collecting
from recorder.duplex_media import record
from recorder.input_stream import Trace

TASKS = {"quote": QUOTE, "rename": RENAME, "motion": CANVAS}
BASE = Path(__file__).resolve().parent.parent


def metadata(root, task, case, seed, browser, **extra):
    manifest = {
        "episode_id": uuid4().hex,
        "mode": "fixture",
        "task": task,
        "case": case,
        "platform": platform.system(),
        "os_version": platform.platform(),
        "adapter": "chromium-headless",
        "version": browser.version,
        "clock": "monotonic_ms",
        "source": "fixture",
        "scale": 1,
        "seed": seed,
        "audio_tracks": [],
        "reset_scope": "fresh_context",
        **SIZE,
        **extra,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    return manifest


def transcode(video, root):
    dest = root / "screen.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-nostdin",
            "-i",
            str(video),
            "-an",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        check=True,
        timeout=120,
    )
    video.unlink()


@asynccontextmanager
async def reset(
    browser, root, task_id, *, seed=0, case="normal", video=True, viewport=None, **extra
):
    if task_id not in TASKS or type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("unknown task or seed")
    url = (BASE / "tasks" / task_id / "index.html").as_uri()
    if task_id == "rename":
        url += "?" + urlencode({"case": case, "seed": seed})
    elif task_id == "motion" and case == "demonstrate":
        url += "?demonstrate=1"
    (root / "frames").mkdir(parents=True)
    (root / "artifacts").mkdir()
    surface = dict(viewport or SIZE)
    if surface != SIZE and (
        task_id != "quote" or surface != {"width": 1920, "height": 1080}
    ):
        raise ValueError("unapproved task viewport")
    timed = video and collecting(root)
    if timed:
        extra["capture_profile"] = "screen/1"
    options = (
        {"record_video_dir": root, "record_video_size": surface}
        if video and not timed
        else {}
    )
    meta = metadata(
        root,
        task_id,
        case,
        seed,
        browser,
        record_video=video or extra.get("capture_profile") in ("duplex/1", "screen/1"),
        **surface,
        **extra,
    )
    ctx = await browser.new_context(
        viewport=surface, offline=True, service_workers="block", **options
    )
    trace = None
    try:
        page = await ctx.new_page()
        trace = Trace(root)
        ex = Executor(
            Browser(page, root, expected_url=url, trace=trace, viewport=surface),
            trace,
            policy=TASKS[task_id],
        )
        session = Session(ex)
        downloads = []

        def downloaded(download):
            downloads.append(download)
            trace.emit("submit", plan_id=ex.plan, name=download.suggested_filename)

        page.on("download", downloaded)
        try:
            await page.goto(url)
            trace.emit(
                "reset",
                episode_id=meta["episode_id"],
                scope=meta["reset_scope"],
                plan_id=ex.plan,
                **surface,
            )
            async with record(session, root) if timed else nullcontext():
                await ex.observe()
                yield session, page, downloads
        finally:
            await session.close()
    finally:
        try:
            await ctx.close()
        finally:
            if trace is not None:
                trace.close()
    if video and not timed:
        await asyncio.to_thread(transcode, await page.video.path(), root)
