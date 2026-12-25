"""Offline speech-inhibition benchmark on the disposable quote page."""

import argparse
import asyncio
import json
import os
import wave
from contextlib import ExitStack
from pathlib import Path

from playwright.async_api import async_playwright

from core.action_chunk import Slice
from core.episode import reset
from inference.action_dsl import bind
from realtime.asr import ChineseCTC, mic_blocks, wav_blocks
from realtime.echo import FilteredRecognizer
from realtime.voice import recognize
from recorder.audio import AudioTracks
from recorder.batches import batch_dir

BASE = Path(__file__).resolve().parent


async def run(browser, root, engine, blocks, *, retain=False, source="wav"):
    async with reset(
        browser,
        root,
        "quote",
        case="voice",
        speech_source=source,
        reference_filter=isinstance(engine, FilteredRecognizer),
        audio_tracks=["user"] if retain else [],
    ) as (session, _, downloads):
        ex = session.ex
        tracks = AudioTracks(root, ex.log, ["user"] if retain else [])
        blocked = False

        async def pending():
            nonlocal blocked
            try:
                await session.step(
                    bind(Slice(0, "click", (500, 655)), ex.plan, ex.frame)
                )
            except PermissionError:
                blocked = True
                ex.log.emit("submit_inhibited", plan_id=ex.plan, frame_id=ex.frame)

        try:
            for op, val in [
                ("click", (625, 357)),
                ("type", "90"),
                ("click", (625, 482)),
                ("type", "180"),
            ]:
                if (await session.step(bind(Slice(0, op, val), ex.plan, ex.frame)))[
                    "status"
                ] != "ACK":
                    raise RuntimeError("quote preparation failed")
            ex.log.emit("listen", origin=source)
            stats = await recognize(
                session, engine, blocks, tracks=tracks, on_pending=pending
            )
            await ex.observe()
            stats["paused"] = ex.stop.is_set()
            stats["blocked"] = blocked
            stats["held"] = sorted(ex.held)
            if isinstance(engine, FilteredRecognizer):
                stats["echo"] = engine.stats()
                ex.log.emit("echo_filter", **stats["echo"])
        finally:
            tracks.close()
    result = {
        "passed": bool(
            blocked
            and not downloads
            and stats["recognized_characters"]
            and not stats["held"]
            and (stats["paused"] or stats["intent"] == "backchannel")
        ),
        "task_success": False,
        "case": "voice",
        "commits": len(downloads),
        "source": source,
        "retained_audio": retain,
        **stats,
    }
    (root / "verdict.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result


async def main(root, args):
    engine = await asyncio.to_thread(ChineseCTC, args.model)
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.getenv("REFLEX_CHROME"))
        try:
            source = "wav" if args.wav else "microphone"
            blocks = wav_blocks(args.wav) if args.wav else mic_blocks(args.mic_seconds)
            with ExitStack() as stack:
                if args.reference:
                    ref = stack.enter_context(wave.open(str(args.reference), "rb"))
                    engine = FilteredRecognizer(engine, ref, args.delay_ms)
                result = await run(
                    browser, root, engine, blocks, retain=args.keep_audio, source=source
                )
            print(result, flush=True)
            if not result["passed"]:
                raise RuntimeError(
                    "no verified interruption; need at least one recognized partial"
                )
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--reference", type=Path, help="Synchronized playback reference for --wav"
    )
    parser.add_argument(
        "--delay-ms", type=int, default=0, help="Measured reference delay"
    )
    parser.add_argument(
        "--model",
        required=True,
        type=Path,
        help="directory with model.int8.onnx and tokens.txt",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--wav", type=Path)
    group.add_argument(
        "--mic-seconds",
        type=int,
        choices=range(1, 31),
        metavar="1..30",
        help="explicitly read the local default mic",
    )
    parser.add_argument(
        "--keep-audio", action="store_true", help="save the input in user.wav"
    )
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    if (args.reference and not args.wav) or (args.delay_ms and not args.reference):
        parser.error("the echo filter requires an input WAV and a reference WAV")
    with batch_dir(BASE, "voice", args.collect) as root:
        asyncio.run(main(root, args))
