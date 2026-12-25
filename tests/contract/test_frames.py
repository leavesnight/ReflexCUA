import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from PIL import Image

from realtime.frames import Feed


class ColdEncoder(Feed):
    async def encode(self, path):
        _, im = await self.queue.get()
        await asyncio.sleep(0.12)
        self.initial_reads = self.device.image.call_count
        self.ready.set()
        self.index = 1
        path.write_bytes(im.tobytes())
        while await self.queue.get() is not None:
            self.index += 1


class Recording(IsolatedAsyncioTestCase):
    async def test_startup_does_not_fill_queue(self):
        device = Mock()
        device.image.return_value = Image.new("RGB", (32, 32))
        feed = ColdEncoder(device, Mock(now=Mock(return_value=1)), fps=100)
        feed.queue = asyncio.Queue(maxsize=2)
        with TemporaryDirectory() as tmp:
            async with feed.record(Path(tmp) / "test.rgb"):
                self.assertEqual(feed.initial_reads, 1)
                self.assertGreater(device.image.call_count, 1)
                self.assertFalse(feed.dropped)
        self.assertGreater(feed.index, 1)
        self.assertFalse(feed.dropped)

    async def test_flowing_queue_overrun_is_reported(self):
        device = Mock()
        device.image.return_value = Image.new("RGB", (32, 32))
        trace = Mock()
        feed = Feed(device, trace, fps=60)
        feed.queue = asyncio.Queue(maxsize=1)
        feed.queue.put_nowait((0, device.image()))
        task = asyncio.create_task(feed.sample())
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(feed.dropped, 1)
        trace.emit.assert_any_call("video_gap", dropped=1)
