"""Test speech events during a real drag and W+D hold on an offline task page."""

import argparse
import asyncio
import json
import os
import platform
import wave
from dataclasses import asdict
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from benchmarks.report import metrics
from core.action_chunk import CANVAS, Slice
from core.episode import reset
from inference.action_dsl import bind
from realtime.asr import RATE, ChineseCTC, wav_blocks
from realtime.playback import QUANTUM, play_reference
from realtime.speech import SpeechGate
from realtime.voice import recognize
from recorder.audio import AudioTracks
from recorder.demonstration import assess
from recorder.evidence import check_events, require

# (speaker, partial, final, expected owner before authorized handback)
CASES = {
    "stop": ("user", "停", "停", "paused"),
    "correct": ("user", "改", "改成蓝色", "paused"),
    "cancel": ("user", None, "算了", "paused"),
    "takeover": ("user", None, "我来", "human"),
    "unknown": ("unknown", None, "好", "paused"),
    "backchannel": ("user", None, "嗯", "agent"),
    "playback": ("agent", None, "停", "agent"),
    "system": ("system", None, "我来", "agent"),
}


async def must_refuse_resume(session):
    try:
        await session.resume()
    except PermissionError:
        return
    raise RuntimeError("resume incorrectly granted")


async def duplex(session, model, root):
    """Use two known local fixtures, without a microphone or sound output."""
    recognizer, user, reference = model
    tracks = AudioTracks(root, session.ex.log, ("agent", "user"))
    try:
        async with asyncio.TaskGroup() as group:
            output = group.create_task(
                play_reference(session, session.ex.plan, reference, tracks=tracks)
            )
            await asyncio.sleep(0.22)
            stats = await recognize(
                session, recognizer, wav_blocks(user), tracks=tracks
            )
    finally:
        meta = tracks.close()
    end = output.result()
    played = end["played_samples"]
    require(
        end["reason"] == "revoked" and 0 < played < len(reference) // 2,
        "reference not cut",
    )
    with wave.open(str(root / "agent.wav"), "rb") as f:
        require(
            f.getnframes() == played
            and f.readframes(played) == reference[: 2 * played],
            "wrong agent prefix",
        )
    with (
        wave.open(str(root / "user.wav"), "rb") as f,
        wave.open(str(user), "rb") as source,
    ):
        require(
            f.getnframes() == stats["samples"] == source.getnframes()
            and f.readframes(stats["samples"]) == source.readframes(stats["samples"]),
            "user audio lost during cancellation",
        )
    require(meta["missing"] == ["system"], "unexpected audio track")
    require(bool(meta["activity_overlap_ms"]), "no active digital speech overlap")
    stats["duplex"] = {
        "output": "digital",
        "played_samples": played,
        "discarded_samples": end["requested_samples"] - played,
        "user_samples": stats["samples"],
        "active_overlap_ms": round(
            sum(b - a for a, b in meta["activity_overlap_ms"]), 3
        ),
        "rate": RATE,
    }
    return stats


async def stimulate(session, case, model, root):
    if case == "wav":
        stats = await duplex(session, model, root)
        require(
            stats["recognized_characters"] > 0 and stats["partials"] > 0,
            "no speech recognized",
        )
        return "paused", stats
    speaker, partial, final, owner = CASES[case]
    gate = SpeechGate(session, keep_text=False)
    if partial is not None:
        await gate.accept(1, partial, speaker=speaker, final=False)
        require(
            not session.ex.held and session.ex.stop.is_set(),
            "release delayed until final",
        )
        await must_refuse_resume(session)
        await asyncio.sleep(0.16)
    await gate.accept(1, final, speaker=speaker, final=True)
    duplicate = await gate.accept(1, final, speaker=speaker, final=True)
    require(duplicate == "ignore", "duplicate final")
    return owner, None


async def trial(browser, root, case, model=None):
    require(case in CASES or (case == "wav" and model), "unsupported trial")
    async with reset(
        browser,
        root,
        "motion",
        case=case,
        video=False,
        audio_tracks=["user", "agent"] if case == "wav" else [],
    ) as (
        session,
        page,
        downloads,
    ):
        ex = session.ex

        def block(*actions):
            return {
                "plan_id": ex.plan,
                "frame_id": ex.frame,
                "actions": [asdict(a) for a in actions],
            }

        move = await session.step(block(Slice(0, "move", (220, 450))))
        require(move["status"] == "ACK", "cursor start")
        held = await session.step(
            block(
                Slice(0, "down", "left"),
                Slice(25, "keydown", "w"),
                Slice(50, "keydown", "d"),
                Slice(90, "move", (385, 450)),
            )
        )
        require(held["held_after"] == ["key:d", "key:w", "left"], "no active gesture")
        due = 850 if case == "wav" else 325
        async with asyncio.TaskGroup() as g:
            queued = g.create_task(
                session.step(
                    block(
                        Slice(due, "move", (705, 450)),
                        Slice(due + 30, "keyup", "d"),
                        Slice(due + 60, "keyup", "w"),
                        Slice(due + 90, "up", "left"),
                    )
                )
            )
            await asyncio.sleep(0.055)
            require(ex.in_flight, "missing pending action")
            ex.log.emit("stimulus", case=case)
            owner, stats = await stimulate(session, case, model, root)
        stopped = owner != "agent"
        result = queued.result()
        require(
            session.owner == owner and not ex.held and not downloads, "owner or release"
        )
        require(
            result["executed_count"] == (0 if stopped else 4)
            and result["stop_reason"] == ("interrupt" if stopped else "complete"),
            "unexpected continuation",
        )
        if stopped:
            if owner == "human" or case == "cancel":
                await must_refuse_resume(session)
            await session.resume(
                new_goal=case == "cancel", human_release=owner == "human"
            )
            rejected = await session.step(
                bind(Slice(0, "move", (705, 450)), 1, ex.frame)
            )
            require(rejected["status"] == "STALE_PLAN", "old action not rejected")
        # Harness only. The browser's pointer and key events are independent of receipts.
        async with page.expect_download(timeout=3000) as download:
            require(
                await ex.step(
                    ex.plan, ex.frame, [Slice(0, "click", (165, 836))], purpose="export"
                )
                == 1,
                "export",
            )
        await (await download.value).save_as(root / "motion.jsonl")
        require(len(downloads) == 1, "download count")
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    check_events(rows, CANVAS, root, (960, 640))
    stats_log = metrics(rows)
    require(
        stats_log["ownership_violations"]
        == stats_log["unconfirmed_stops"]
        == stats_log["stale_dispatches"]
        == 0,
        "dispatch or stop violation",
    )
    target = [
        json.loads(line)
        for line in (root / "motion.jsonl").read_text("utf8").splitlines()
    ]
    quality, _ = assess(target, source="agent")
    expected = [
        ("down", None),
        ("keydown", "KeyW"),
        ("keydown", "KeyD"),
        ("move", None),
    ]
    if not stopped:
        expected.append(("move", None))
    expected.extend([("keyup", "KeyD"), ("keyup", "KeyW"), ("up", None)])
    require(
        quality["passed"] and [(r["op"], r.get("key")) for r in target] == expected,
        "application input mismatch",
    )

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    require(
        len(of("stopped")) == len(of("interrupt")) == int(stopped),
        "duplicate or missed stop",
    )
    require(
        [r["button"] for r in of("cleanup")]
        == (["key:d", "key:w", "left"] if stopped else []),
        "release mismatch",
    )
    result = {
        "case": case,
        "stopped": stopped,
        "target_events": len(target),
        "owner": owner,
    }
    if stopped:
        receipt = of("stopped")[0]
        require(
            not any(
                r["plan_id"] == 1 and r["seq"] > of("interrupt")[0]["seq"]
                for r in of("dispatch")
            ),
            "stale dispatch",
        )
        require(
            of("cleanup")[-1]["timestamp_ms"] <= receipt["stopped_ms"],
            "stop acknowledged before release",
        )
        result["stop_ms"] = round(receipt["stopped_ms"] - receipt["received_ms"], 3)
        if stats:
            (activity,) = of("speech_activity")
            (end,) = of("playback_end")
            (start,) = of("playback_start")
            acks = of("playback_ack")
            require(
                start["seq"]
                < acks[0]["seq"]
                <= acks[-1]["seq"]
                < activity["seq"]
                < end["seq"]
                and all(r["plan_id"] == 1 for r in [start, *acks, end])
                and end["reason"] == "revoked"
                and end["played_samples"] == stats["duplex"]["played_samples"]
                and [r["played_samples"] for r in acks]
                == list(range(QUANTUM, end["played_samples"] + 1, QUANTUM)),
                "unexpected agent output around interruption",
            )
            result["duplex"] = {
                **stats["duplex"],
                "activity_to_output_close_ms": round(
                    end["timestamp_ms"] - activity["timestamp_ms"], 3
                ),
            }
            require(
                activity["seq"] < receipt["seq"] < of("partial")[0]["seq"],
                "did not brake on activity",
            )
            result["activity_to_stop_ms"] = round(
                receipt["stopped_ms"] - activity["timestamp_ms"], 3
            )
            result["first_partial_from_wav_start_ms"] = stats["first_partial_ms"]
    return result


async def measure(repeat=1, asr=None):
    records = []
    with TemporaryDirectory() as tmp:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                for i in range(repeat):
                    cases = list(CASES)
                    if asr:
                        cases.append("wav")
                    for case in cases:
                        model = None
                        if case == "wav":
                            reference = b"".join(
                                [
                                    pcm
                                    async for _, pcm in wav_blocks(
                                        asr / "test_wavs" / f"{1 - i % 2}.wav",
                                        realtime=False,
                                    )
                                ]
                            )
                            model = (
                                await asyncio.to_thread(ChineseCTC, asr),
                                asr / "test_wavs" / f"{i % 2}.wav",
                                reference,
                            )
                        records.append(
                            await trial(browser, Path(tmp) / f"{i}-{case}", case, model)
                        )
            finally:
                await browser.close()
    stops = sorted(r["stop_ms"] for r in records if r["stopped"])
    return {
        "platform": platform.system(),
        "passed": len(records),
        "stops": len(stops),
        "continued": len(records) - len(stops),
        "stale_dispatches": 0,
        "ownership_violations": 0,
        "stop_median_ms": round(median(stops), 3),
        "stop_p95_ms": stops[ceil(0.95 * len(stops)) - 1],
        "trials": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument(
        "--asr", type=Path, help="ChineseCTC model directory with its test_wavs"
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("positive repeat count required")
    print(json.dumps(asyncio.run(measure(args.repeat, args.asr)), indent=2))
