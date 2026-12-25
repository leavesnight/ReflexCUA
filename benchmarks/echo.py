"""Compare streaming transcripts on the same samples before and after AEC."""

import argparse
import json
import wave
from pathlib import Path

from realtime.asr import RATE, SAMPLES, ChineseCTC
from realtime.echo import FRAME, FilteredRecognizer, check_wav


def distance(a, b):
    if len(b) > len(a):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def compare(model, near, far, delay_ms=0, *, guard=True):
    with wave.open(str(near), "rb") as mic, wave.open(str(far), "rb") as ref:
        check_wav(mic)
        check_wav(ref)
        count = min(mic.getnframes(), ref.getnframes()) // FRAME * FRAME
        if not RATE < count <= 120 * RATE:
            raise ValueError("need 1-120 seconds of aligned speech")
        baseline = ChineseCTC(model)
        filtered = FilteredRecognizer(ChineseCTC(model), ref, delay_ms, guard=guard)
        for start in range(0, count, SAMPLES):
            n = min(SAMPLES, count - start)
            pcm = mic.readframes(n)
            if len(pcm) != n * 2:
                raise ValueError("truncated input")
            baseline.read(pcm)
            filtered.read(pcm)
        a, b = baseline.read(b"", final=True), filtered.read(b"", final=True)
        return {
            **filtered.stats(),
            "unused_near": mic.getnframes() - count,
            "unused_far": ref.getnframes() - count,
            "original_chars": len(a),
            "filtered_chars": len(b),
            "text_match": a == b,
            "edit_distance": distance(a, b),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("near", type=Path)
    parser.add_argument("far", type=Path)
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument(
        "--unguarded", action="store_true", help="diagnostic comparison only"
    )
    args = parser.parse_args()
    print(
        json.dumps(
            compare(
                args.model, args.near, args.far, args.delay_ms, guard=not args.unguarded
            )
        )
    )
