"""Optional on-device streaming ASR. No input device is opened on import."""

import asyncio
import wave
from pathlib import Path
from time import perf_counter

RATE = 16000
SAMPLES = 640


class ChineseCTC:
    def __init__(self, model):
        import numpy as np
        from sherpa_onnx import OnlineRecognizer

        self.np = np
        model = Path(model)
        self.engine = OnlineRecognizer.from_zipformer2_ctc(
            tokens=str(model / "tokens.txt"),
            model=str(model / "model.int8.onnx"),
            num_threads=2,
            sample_rate=RATE,
            provider="cpu",
        )
        self.stream = self.engine.create_stream()

    def read(self, pcm, *, final=False):
        if pcm:
            buf = self.np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
            self.stream.accept_waveform(RATE, buf)
        if final:
            self.stream.input_finished()
        while self.engine.is_ready(self.stream):
            self.engine.decode_stream(self.stream)
        return self.engine.get_result(self.stream).strip()


async def wav_blocks(path, *, realtime=True):
    with wave.open(str(path), "rb") as f:
        if (f.getnchannels(), f.getframerate(), f.getsampwidth(), f.getcomptype()) != (
            1,
            RATE,
            2,
            "NONE",
        ):
            raise ValueError("expected 16 kHz s16 mono PCM WAV")
        if not 0 < f.getnframes() <= RATE * 120:
            raise ValueError("provide a single utterance up to two minutes")
        start = perf_counter()
        offset = 0
        while pcm := f.readframes(SAMPLES):
            stop = offset + len(pcm) // 2
            if realtime:
                # Check the sample clock even when a coarse loop timer fires early.
                while (left := start + stop / RATE - perf_counter()) > 0:
                    await asyncio.sleep(left)
            yield offset, pcm
            offset = stop
        if offset != f.getnframes():
            raise ValueError("truncated WAV")


async def mic_blocks(seconds):
    if not 1 <= seconds <= 30:
        raise ValueError("microphone duration must be 1 to 30 seconds")
    import sounddevice as sd

    print(f"正在读取默认麦克风，{seconds} 秒后结束。按 Ctrl+C 可提前停止。", flush=True)
    stream = await asyncio.to_thread(
        sd.RawInputStream, samplerate=RATE, channels=1, dtype="int16", blocksize=SAMPLES
    )
    try:
        await asyncio.to_thread(stream.start)
        for offset in range(0, seconds * RATE, SAMPLES):
            raw, overflow = await asyncio.to_thread(stream.read, SAMPLES)
            if overflow:
                raise RuntimeError("input gap")
            yield offset, bytes(raw)
    finally:
        await asyncio.to_thread(stream.close)
        print("麦克风已关闭。", flush=True)
