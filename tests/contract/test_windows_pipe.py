import asyncio
import os
import sys
from unittest import IsolatedAsyncioTestCase, skipUnless

from realtime.stdio import PipeWorker


@skipUnless(sys.platform == "win32", "Windows pipe cancellation")
class WindowsPipe(IsolatedAsyncioTestCase):
    async def test_unread_pipe_worker_exits_while_peer_remains_open(self):
        import threading

        for reading in (True, False):
            entered = threading.Event()
            r, w = os.pipe()

            def blocked(r=r, w=w, reading=reading, entered=entered):
                entered.set()
                return os.read(r, 1) if reading else os.write(w, bytes(2**20))

            worker = PipeWorker(blocked)
            try:
                request = asyncio.create_task(worker())
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                await asyncio.sleep(0.04)
                self.assertFalse(request.done())
                worker.close()
                worker.close()
                await asyncio.to_thread(worker.thread.join, 2)
                self.assertFalse(worker.thread.is_alive())
                await asyncio.gather(request, return_exceptions=True)
                with self.assertRaises(RuntimeError):
                    await worker()
            finally:
                worker.close()
                os.close(w if reading else r)
                await asyncio.to_thread(worker.thread.join, 2)
                os.close(r if reading else w)
