"""A clocked digital output for testing turn cancellation without a sound device."""

import asyncio
from time import perf_counter

from realtime.asr import RATE
from realtime.voice import active

QUANTUM = RATE // 100


async def play_reference(session, plan_id, pcm, *, tracks=None):
    """Consume authorized mono PCM in 10 ms quanta. Never enqueue a future block."""
    ex = session.ex
    if type(pcm) is not bytes or not 0 < len(pcm) <= 240 * RATE or len(pcm) % 2:
        raise ValueError("expected 16 kHz s16le mono PCM, up to 120 seconds")
    if tracks is not None and (tracks.rate != RATE or "agent" not in tracks.allowed):
        raise PermissionError("digital reference track not authorized")
    if (
        type(plan_id) is not int
        or plan_id != ex.plan
        or session.closed
        or session.owner != "agent"
        or session.pending_speech
        or ex.stop.is_set()
        or session.playback_active
    ):
        raise PermissionError("unavailable or stale playback")
    # A handback replaces ex.stop. Never follow it into the next plan.
    stop = ex.stop
    requested = len(pcm) // 2
    played = 0
    start = ex.log.now()
    origin = perf_counter()
    ex.log.emit(
        "playback_start",
        plan_id=plan_id,
        requested_samples=requested,
        rate=RATE,
        output="digital",
    )
    session.playback_active = True
    reason = "aborted"
    try:
        while played < requested:
            end = min(played + QUANTUM, requested)
            left = origin + end / RATE - perf_counter()
            if not stop.is_set() and left > 0:
                try:
                    await asyncio.wait_for(stop.wait(), left)
                except TimeoutError:
                    pass
                continue
            if (
                stop.is_set()
                or session.closed
                or ex.plan != plan_id
                or session.pending_speech
            ):
                reason = "revoked"
                break
            # Yield rather than flushing a backlog of scheduled output.
            if left < -0.100:
                reason = "underrun"
                break
            block = pcm[2 * played : 2 * end]
            if tracks is not None:
                tracks.append(
                    "agent", start + 1000 * played / RATE, block, active=active(block)
                )
            played = end
            ex.log.emit("playback_ack", plan_id=plan_id, played_samples=played)
            await asyncio.sleep(0)
        else:
            reason = "complete"
    finally:
        session.playback_active = False
        receipt = {
            "plan_id": plan_id,
            "played_samples": played,
            "requested_samples": requested,
            "reason": reason,
        }
        ex.log.emit("playback_end", **receipt)
    return receipt
