"""Capture the isolated task surface independently of the planner and encoder."""

import asyncio
from contextlib import asynccontextmanager
from time import monotonic

import imageio_ffmpeg

from recorder.batches import collecting


class Feed:
    def __init__(self, device, trace, fps=12):
        self.device, self.log, self.fps = device, trace, fps
        self.queue = asyncio.Queue(2 * fps)
        self.latest = None
        self.index = 0
        self.dropped = 0
        self.ready = asyncio.Event()

    def refresh(self):
        image = self.device.image()
        self.latest = (self.log.now(), image)
        return image

    async def sample(self):
        deadline = monotonic()
        while True:
            self.refresh()
            if self.queue.full():
                self.queue.get_nowait()
                self.dropped += 1
                self.log.emit("video_gap", dropped=self.dropped)
            self.queue.put_nowait(self.latest)
            deadline += 1 / self.fps
            if deadline < monotonic():
                self.log.emit("capture_lag", lag_ms=1000 * (monotonic() - deadline))
                deadline = monotonic()
            await asyncio.sleep(max(0, deadline - monotonic()))

    async def encode(self, path):
        first = await self.queue.get()
        if first is None:
            return
        writer = imageio_ffmpeg.write_frames(
            str(path),
            first[1].size,
            fps=self.fps,
            codec="libx264",
            macro_block_size=1,
            output_params=["-preset", "veryfast"],
        )
        await asyncio.to_thread(writer.send, None)
        try:
            item = first
            while item is not None:
                ts, image = item
                await asyncio.to_thread(writer.send, image.tobytes())
                self.log.emit("video_frame", index=self.index, capture_ms=ts)
                self.index += 1
                self.ready.set()
                item = await self.queue.get()
        finally:
            await asyncio.to_thread(writer.close)

    @asynccontextmanager
    async def record(self, path):
        if collecting(path.parent):
            from recorder.duplex_media import record_surface

            async with record_surface(
                self.device, self.log, path.parent, refresh=self.refresh
            ):
                yield self
            return
        # Prime the encoder with one real frame before admitting work. Startup
        # can exceed the entire queue budget on a cold desktop. Once the task
        # is live we still report every overflow and reject incomplete runs.
        started = self.log.now()
        self.refresh()
        self.queue.put_nowait(self.latest)
        async with asyncio.TaskGroup() as group:
            sample = None
            encoder = group.create_task(self.encode(path))
            try:
                async with asyncio.timeout(10):
                    await self.ready.wait()
                self.log.emit("video_ready", startup_ms=self.log.now() - started)
                sample = group.create_task(self.sample())
                await asyncio.sleep(0)
                yield self
            finally:
                if sample is not None:
                    sample.cancel()
                if not encoder.done():
                    await self.queue.put(None)
        if not self.index or not path.stat().st_size:
            raise RuntimeError("missing video")
