"""WebRTC acoustic echo cancellation for already synchronized, authorized PCM."""

import argparse
import json
import math
import wave
from pathlib import Path

from realtime.asr import RATE

FRAME = RATE // 100


class Echo:
    def __init__(self, delay_ms=0, *, guard=True):
        import numpy as np
        from pywebrtc_audio import AudioProcessor

        if type(delay_ms) is not int or not 0 <= delay_ms <= 500:
            raise ValueError("expected a measured playback delay of 0-500 ms")
        self.np = np
        self.ap = AudioProcessor(
            sample_rate=RATE,
            num_channels=1,
            echo_cancellation=True,
            noise_suppression=False,
            auto_gain_control=False,
            stream_delay_ms=delay_ms,
        )
        self.samples = 0
        self.near_energy = 0.0
        self.out_energy = 0.0
        self.delay = delay_ms
        self.guard = guard
        self.history = b""
        self.bypassed = 0
        self.streak = 0

    def matches(self, capture, reference):
        # Require strong evidence of the supplied playback signal. Incorrect
        # delays, unrelated speech or ambiguous blocks favor the raw microphone.
        np = self.np
        delay = self.delay * RATE // 1000 * 2
        stream = self.history + reference
        missing = delay - len(self.history)
        aligned = bytes(missing) + stream
        self.history = stream[-delay:] if delay else b""
        a = capture.astype("float64").reshape(-1, FRAME)
        b = (
            np.frombuffer(aligned, dtype="<i2", count=len(capture))
            .astype("float64")
            .reshape(-1, FRAME)
        )
        a -= a.mean(axis=1, keepdims=True)
        b -= b.mean(axis=1, keepdims=True)
        energy = (a * a).sum(axis=1) * (b * b).sum(axis=1)
        match = (a * b).sum(axis=1) ** 2 > 0.85**2 * energy
        match[: math.ceil(missing / (2 * FRAME))] = False
        # Brief correlation peaks can occur between different speakers.
        # Wait for 40 ms of agreement and pass through on the first mismatch.
        for i, value in enumerate(match):
            self.streak = min(4, self.streak + 1) if value else 0
            match[i] = self.streak == 4
        return match.repeat(FRAME)

    def process(self, near, far):
        if not near or len(near) != len(far) or len(near) % (FRAME * 2):
            raise ValueError("need matching 10 ms frames")
        np = self.np
        a = np.frombuffer(near, dtype="<i2").copy()
        b = np.frombuffer(far, dtype="<i2").copy()
        power = a.astype("float64") ** 2
        matched = self.matches(a, far) if self.guard else None
        clean = self.ap.process(a, b)
        if clean.shape != a.shape or not np.isfinite(clean).all():
            raise RuntimeError("invalid echo filter output")
        if self.guard:
            self.bypassed += int((~matched).sum())
            clean = np.where(matched, clean, np.frombuffer(near, dtype="<i2"))
        # Keep the first second for convergence, but exclude it from the measurement.
        skip = max(0, RATE - self.samples)
        self.near_energy += float(power[skip:].sum())
        self.out_energy += float((clean[skip:].astype("float64") ** 2).sum())
        self.samples += len(a)
        return clean.astype("<i2").tobytes()

    def stats(self):
        ratio = self.near_energy / max(1, self.out_energy)
        return {
            "processed_samples": self.samples,
            "delay_ms": self.delay,
            "guard": self.guard,
            "bypassed_samples": self.bypassed,
            "measured_samples": max(0, self.samples - RATE),
            "attenuation_db": round(10 * math.log10(ratio), 2) if ratio else None,
        }


def check_wav(stream):
    if (
        stream.getframerate(),
        stream.getnchannels(),
        stream.getsampwidth(),
        stream.getcomptype(),
    ) != (RATE, 1, 2, "NONE"):
        raise ValueError("expected 16 kHz mono PCM16")


class FilteredRecognizer:
    """Align a supplied playback WAV to the incoming blocks. Preserve original tracks."""

    def __init__(self, engine, reference, delay_ms=0, *, guard=True):
        check_wav(reference)
        self.echo = Echo(delay_ms, guard=guard)
        self.engine = engine
        self.reference = reference
        self.tail = 0

    def read(self, pcm, *, final=False):
        if self.tail and pcm:
            raise ValueError("partial 10 ms block before stream end")
        if pcm:
            far = self.reference.readframes(len(pcm) // 2)
            if len(far) != len(pcm) or len(pcm) % 2:
                raise ValueError("reference ended before capture")
            size = len(pcm) // (FRAME * 2) * FRAME * 2
            self.tail = (len(pcm) - size) // 2
            if size:
                pcm = self.echo.process(pcm[:size], far[:size]) + pcm[size:]
        return self.engine.read(pcm, final=final)

    def stats(self):
        return {**self.echo.stats(), "unprocessed_tail_samples": self.tail}


def measure(near, far, delay_ms=0):
    echo = Echo(delay_ms)
    with wave.open(str(near), "rb") as mic, wave.open(str(far), "rb") as ref:
        check_wav(mic)
        check_wav(ref)
        samples = min(mic.getnframes(), ref.getnframes())
        if samples <= RATE + FRAME:
            raise ValueError("provide more than one second of overlap")
        for _ in range(samples // FRAME):
            a, b = mic.readframes(FRAME), ref.readframes(FRAME)
            echo.process(a, b)
        return {
            **echo.stats(),
            "unused_near": mic.getnframes() - echo.samples,
            "unused_far": ref.getnframes() - echo.samples,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("near", type=Path)
    parser.add_argument("far", type=Path)
    parser.add_argument("--delay-ms", type=int, default=0)
    args = parser.parse_args()
    print(json.dumps(measure(args.near, args.far, args.delay_ms)))
