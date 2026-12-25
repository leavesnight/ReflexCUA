"""Bounded, independently paced input and speech recognition for one utterance."""

import asyncio
import math
from contextlib import aclosing
from struct import iter_unpack

from realtime.asr import RATE
from realtime.speech import SpeechGate


def active(pcm):
    """Small energy gate. It inhibits input and never grants permission."""
    if not pcm or len(pcm) % 2:
        raise ValueError("unaligned PCM")
    power = sum(v * v for (v,) in iter_unpack("<h", pcm))
    return math.sqrt(power / (len(pcm) // 2)) >= 350


async def recognize(
    session, engine, blocks, *, tracks=None, turn=1, on_pending=None, keep_text=False
):
    gate = SpeechGate(session, keep_text=False)
    log = session.ex.log
    q = asyncio.Queue(32)
    origin = None
    started = None
    result = {"samples": 0, "partials": 0, "first_partial_ms": None, "intent": None}

    async def producer():
        nonlocal origin, started
        async with aclosing(blocks):
            async for offset, pcm in blocks:
                if offset != result["samples"]:
                    raise RuntimeError("missing or reordered audio")
                if origin is None:
                    origin = max(0, log.now() - 500 * len(pcm) / RATE)
                timestamp = origin + offset * 1000 / RATE
                activity = active(pcm)
                if started is None and activity:
                    started = log.now()
                    log.emit(
                        "speech_activity", turn=turn, track="user", audio_ms=timestamp
                    )
                    await gate.accept(turn, "", speaker="user", final=False)
                if tracks and "user" in tracks.allowed:
                    tracks.append("user", timestamp, pcm, active=activity)
                result["samples"] += len(pcm) // 2
                if q.full():
                    raise RuntimeError("recognition queue overrun")
                q.put_nowait(pcm)
        await q.put(None)

    async def consume():
        previous = ""
        while (pcm := await q.get()) is not None:
            value = await asyncio.to_thread(engine.read, pcm)
            if not value or value == previous:
                continue
            previous = value
            result["partials"] += 1
            if result["first_partial_ms"] is None:
                result["first_partial_ms"] = round(log.now() - origin, 2)
            log.emit(
                "partial",
                turn=turn,
                length=len(value),
                **({"text": value} if keep_text else {}),
            )
            kind = await gate.accept(turn, value, speaker="user", final=False)
            if result["partials"] == 1 and on_pending:
                await on_pending()
            if kind in ("takeover", "cancel", "pause"):
                result["intent"] = kind
        value = await asyncio.to_thread(engine.read, b"", final=True)
        result["recognized_characters"] = len(value)
        if keep_text:
            result["transcript"] = value
            log.emit("transcript", source="asr", turn=turn, text=value, final=True)
        if (
            not value
            and (started is not None or previous)
            and not session.ex.stop.is_set()
        ):
            # Unresolved activity must not silently authorize a queued save.
            await session.interrupt("unrecognized speech", "asr")
        final = await gate.accept(turn, value, speaker="user", final=True)
        if final != "ignore" or not result["intent"]:
            result["intent"] = final
        result["elapsed_ms"] = round(
            log.now() - (origin if origin is not None else log.now()), 2
        )

    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(producer())
            tg.create_task(consume())
    except BaseException:
        if not session.ex.stop.is_set():
            await session.interrupt("audio stream unavailable", "system")
        log.emit("audio_gap", turn=turn)
        raise
    return result
