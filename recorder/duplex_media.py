"""A single time origin for sampled video, clocked digital playback and input WAVs."""

import asyncio
import itertools
import json
import math
import subprocess
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
from PIL import Image

from realtime.asr import RATE
from realtime.voice import active
from recorder.evidence import asset, load, require

FPS = 6
ROLES = ("user", "agent")
STATES = ("quiet", "user", "agent", "both")


def write_json(path, obj):
    with path.open("x", encoding="utf8") as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def sample_number(ms):
    return round(ms * RATE / 1000)


def read_pcm(path, count):
    with wave.open(str(path), "rb") as source:
        require(
            (
                source.getsampwidth(),
                source.getframerate(),
                source.getnchannels(),
                source.getnframes(),
            )
            == (2, RATE, 1, count),
            "audio format or length mismatch",
        )
        data = source.readframes(count)
    require(len(data) == count * 2, "truncated track")
    return data


def align(packed, segments, origin, count):
    """Use sample positions, never concatenate disjoint speaking turns."""
    end = offset = 0
    output = bytearray(2 * count)
    for seg in segments:
        pos = sample_number(seg["start_ms"] - origin)
        n = seg["samples"]
        require(
            type(n) is int
            and n > 0
            and end <= pos
            and pos + n <= count
            and seg["offset_samples"] == offset
            and abs(seg["end_ms"] - seg["start_ms"] - 1000 * n / RATE) < 0.001,
            "audio timing or offset mismatch",
        )
        block = packed[2 * offset : 2 * (offset + n)]
        require(
            len(block) == 2 * n and seg["active"] is active(block),
            "missing or mislabelled audio",
        )
        output[2 * pos : 2 * (pos + n)] = block
        offset += n
        end = pos + n
    require(2 * offset == len(packed), "unused samples")
    return bytes(output)


def activity(tracks):
    """Run-length encoding of measured 10 ms energy. This is not a dialogue-act label."""
    require(
        len(tracks["user"]) == len(tracks["agent"]) > 0
        and len(tracks["user"]) % 2 == 0,
        "track sizes differ",
    )
    size = RATE // 100 * 2
    spans = []
    for i in range(0, len(tracks["user"]), size):
        mask = sum(
            1 << k for k, role in enumerate(ROLES) if active(tracks[role][i : i + size])
        )
        end = min(i + size, len(tracks["user"])) * 500 / RATE
        state = STATES[mask]
        if not spans or spans[-1]["state"] != state:
            spans.append({"start_ms": i * 500 / RATE, "state": state})
        spans[-1]["end_ms"] = end
    return spans


def projection(stamps, duration_ms, fps=FPS):
    """Present the last *available* image at each tick. No future frames."""
    require(
        stamps
        and stamps[0] == 0
        and all(a < b for a, b in itertools.pairwise(stamps))
        and stamps[-1] <= duration_ms
        and 0 < duration_ms <= 300_000,
        "invalid video clock",
    )
    index = 0
    for tick in range(math.ceil(duration_ms * fps / 1000)):
        while index + 1 < len(stamps) and stamps[index + 1] <= tick * 1000 / fps:
            index += 1
        yield index


class Screen:
    """Record only a task-owned, isolated surface. No global screen capture."""

    def __init__(self, adapter, log, folder, refresh=None):
        self.refresh = refresh
        self.size = getattr(adapter, "size", None)
        self.adapter = adapter
        self.log = log
        self.folder = folder
        self.stamps = []
        self.stop = asyncio.Event()

    async def snap(self):
        target = self.folder / f"{len(self.stamps)}.png"
        device = self.adapter
        if self.refresh:
            im = self.refresh()
            ts = self.log.now()
            if not self.stamps:
                self.size = im.size
            await asyncio.to_thread(im.save, target, compress_level=1)
        elif hasattr(device, "page"):
            device.guard()
            png = await device.page.screenshot(timeout=3000)
            device.guard()
            ts = self.log.now()
            await asyncio.to_thread(target.write_bytes, png)
        else:

            def observe():
                im = device.observer.image()
                stamp = self.log.now()
                im.save(target, compress_level=1)
                return stamp

            # XGetImage can stall on software rendering. Never block the speech gate
            # or close the private display with a capture still in progress.
            worker = asyncio.create_task(asyncio.to_thread(observe))
            try:
                ts = await asyncio.shield(worker)
            finally:
                await worker
        self.log.emit("video_frame", index=len(self.stamps), capture_ms=ts)
        self.stamps.append(ts)

    async def sample(self):
        while not self.stop.is_set():
            wait = max(0, (self.stamps[-1] + 1000 / FPS - self.log.now()) / 1000)
            try:
                await asyncio.wait_for(self.stop.wait(), wait)
                break
            except TimeoutError:
                await self.snap()
        await self.snap()
        self.end = self.log.now() + 1000 / FPS

    @staticmethod
    def audio(root, origin, count, supplied):
        data = load(root, "audio.json")
        streams = {}
        audio = root / "audio"
        audio.mkdir()
        for role in ROLES:
            segments = data["segments"][role]
            require(segments, "both audio tracks required")
            source = read_pcm(
                asset(root, role + ".wav"), sum(s["samples"] for s in segments)
            )
            streams[role] = align(source, segments, origin, count)
            with wave.open(str(audio / (role + ".wav")), "wb") as f:
                f.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                f.writeframes(streams[role])
        spans = activity(streams)
        require(
            {s["state"] for s in spans} == set(STATES), "no simultaneous voice activity"
        )
        return {
            "audio_rate": RATE,
            "audio_samples": count,
            "tracks": {r: f"audio/{r}.wav" for r in ROLES},
            "speech_activity": spans,
            "activity_method": "local energy, 10 ms, RMS >= 350 (PCM16)",
            "dialogue_source": "synthetic_tts_with_supplied_correction"
            if supplied
            else "synthetic_tts",
        }

    @staticmethod
    def mux(temp, out, audio):
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-loglevel",
                "error",
                "-nostdin",
                "-n",
                "-i",
                str(temp),
                "-i",
                str(audio / "user.wav"),
                "-i",
                str(audio / "agent.wav"),
                "-filter_complex",
                "[1:a][2:a]amix=inputs=2:duration=longest:normalize=0,volume=0.72[mix]",
                "-map",
                "0:v",
                "-map",
                "[mix]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(out),
            ],
            check=True,
            timeout=120,
        )

    def render(self, root, dialogue):
        origin = self.stamps[0]
        stamps = [t - origin for t in self.stamps]
        schedule = list(projection(stamps, self.end - origin))
        extras = {}
        if dialogue is not None:
            extras = self.audio(
                root, origin, round(len(schedule) * RATE / FPS), dialogue.external
            )
        gap = max(b - a for a, b in itertools.pairwise(stamps))
        require(gap <= 1000, "screen capture gap exceeded one second")
        temp = self.folder / "video.mp4"
        writer = imageio_ffmpeg.write_frames(
            str(temp),
            self.size,
            fps=FPS,
            codec="libx264",
            macro_block_size=1,
            quality=None,
            output_params=[
                "-threads",
                "3",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-g",
                str(FPS),
            ],
        )
        writer.send(None)
        try:
            last = None
            for idx in schedule:
                if idx != last:
                    with Image.open(self.folder / f"{idx}.png") as im:
                        require(im.size == self.size, "video dimensions changed")
                        frame = im.convert("RGB").tobytes()
                    last = idx
                writer.send(frame)
        finally:
            writer.close()
        out = root / "screen.mp4"
        if dialogue is not None:
            self.mux(temp, out, root / "audio")
        else:
            import shutil

            with temp.open("rb") as src, out.open("xb") as dest:
                shutil.copyfileobj(src, dest)
        require(
            imageio_ffmpeg.count_frames_and_secs(str(out))[0] == len(schedule),
            "video length mismatch",
        )
        write_json(
            root / "timeline.json",
            {
                "clock": "perf_counter_ns",
                "origin_ms": origin,
                "duration_ms": 1000 * len(schedule) / FPS,
                "fps": FPS,
                "video_frame_sources": schedule,
                "captured_ms": stamps,
                "max_capture_gap_ms": gap,
                **extras,
            },
        )


def record(session, root, dialogue=None):
    return record_surface(
        session.ex.adapter, session.ex.log, root, session=session, dialogue=dialogue
    )


@asynccontextmanager
async def record_surface(
    device, log, root, *, session=None, dialogue=None, refresh=None
):
    """Only record the guarded, task-owned window, never the login desktop."""
    with TemporaryDirectory(prefix="reflex-screen-") as tmp:
        screen = Screen(device, log, Path(tmp), refresh)
        device.guard()
        if hasattr(device, "page"):
            title = await device.page.title()
        elif hasattr(device, "hwnd"):
            import win32gui
            import win32process

            # The Beacon target is a Tk canvas child. Its guarded top-level
            # window owns the title, while input stays on the canvas.
            window = win32gui.GetAncestor(device.hwnd, 2)
            require(
                win32process.GetWindowThreadProcessId(window)[1] == device.pid,
                "window owner changed",
            )
            title = win32gui.GetWindowText(window)
        else:
            title = (
                device.win if hasattr(device, "win") else device.window
            ).get_wm_name()
        require(isinstance(title, str) and title.strip(), "unknown window title")
        log.emit("window", title=title)
        await screen.snap()
        if not dialogue:
            from recorder.trajectory import task_goal

            goal = task_goal(load(root, "manifest.json"))
            if goal:
                log.emit("goal", source="script_text", goal=goal, plan_id=1)
        if dialogue:
            dialogue.start(session, root)
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(screen.sample())
                try:
                    if dialogue:
                        await dialogue.request()
                        await session.ex.observe()
                    yield
                    await asyncio.sleep(0.6)
                finally:
                    screen.stop.set()
        finally:
            if dialogue:
                dialogue.finish()
        await asyncio.to_thread(screen.render, root, dialogue)
