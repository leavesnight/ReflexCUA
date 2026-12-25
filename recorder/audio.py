"""Opt-in PCM sink for already authorized audio streams. No device access."""

import json
import math
import wave
from contextlib import ExitStack

TRACKS = ("user", "agent", "system")


def residual_rms(microphone, reference):
    """Single aligned frame projection. A simple echo indicator, not full acoustic AEC."""
    if len(microphone) != len(reference) or not microphone:
        raise ValueError("unaligned frames")
    power = sum(p * p for p in reference)
    gain = (
        sum(m * p for m, p in zip(microphone, reference, strict=True)) / power
        if power
        else 0
    )
    return math.sqrt(
        sum((m - gain * p) ** 2 for m, p in zip(microphone, reference, strict=True))
        / len(microphone)
    )


class AudioTracks:
    def __init__(self, root, trace, allowed=(), rate=16000):
        if not set(allowed) <= set(TRACKS) or rate not in (16000, 24000, 48000):
            raise ValueError("track configuration")
        self.root, self.log, self.rate = root, trace, rate
        self.allowed = frozenset(allowed)
        self.files = {}
        self.stack = ExitStack()
        self.segments = {k: [] for k in TRACKS}

    def append(self, track, start_ms, pcm):
        if track not in self.allowed:
            raise PermissionError("track disabled")
        if (
            not isinstance(pcm, bytes)
            or not pcm
            or len(pcm) % 2
            or not math.isfinite(start_ms)
            or start_ms < 0
        ):
            raise ValueError("expected timestamped s16le mono")
        segments = self.segments[track]
        if segments and start_ms < segments[-1]["end_ms"] - 0.01:
            raise ValueError("overlap within track")
        if track not in self.files:
            path = self.root / (track + ".wav")
            if path.exists():
                raise FileExistsError(path)
            f = self.stack.enter_context(wave.open(str(path), "wb"))  # noqa: SIM115 - ExitStack owns the track
            f.setparams((1, 2, self.rate, 0, "NONE", "not compressed"))
            self.files[track] = f
        f = self.files[track]
        gap = start_ms - segments[-1]["end_ms"] if segments else 0
        info = {
            "start_ms": start_ms,
            "end_ms": start_ms + 500 * len(pcm) / self.rate,
            "offset_samples": f.tell(),
            "samples": len(pcm) // 2,
            "gap_ms": max(0, gap),
        }
        f.writeframesraw(pcm)
        segments.append(info)
        self.log.emit("audio", track=track, **info)

    def close(self):
        self.stack.close()
        meta = {
            "rate": self.rate,
            "format": "s16le mono",
            "missing": [t for t in TRACKS if not self.segments[t]],
            "segments": self.segments,
        }
        (self.root / "audio.json").write_text(
            json.dumps(meta, indent=2), encoding="utf8"
        )
        return meta
