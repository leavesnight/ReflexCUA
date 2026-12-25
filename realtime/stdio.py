"""Keep dedicated bridge pipe I/O outside the executor and its shutdown path."""

import asyncio
import json
import os
import sys
from queue import Queue
from threading import Event, Thread


class PipeWorker:
    """One blocking operation at a time. No buffered Python stream locks on exit."""

    def __init__(self, operation):
        self.operation = operation
        self.requests = Queue(maxsize=2)
        self.closed = Event()
        self.handle = None
        self.thread = Thread(target=self.work, daemon=True)
        self.thread.start()

    async def __call__(self, *args):
        if self.closed.is_set():
            raise RuntimeError("pipe worker closed")
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self.requests.put_nowait((loop, future, args))
        return await future

    @staticmethod
    def complete(future, result, error):
        if future.done():
            return
        if error is None:
            future.set_result(result)
        else:
            future.set_exception(error)

    def work(self):
        if sys.platform == "win32":
            # Duplicate this worker's own pseudo-handle while inside the worker.
            # Never open a thread by a potentially recycled numeric ID.
            import win32api
            import win32con

            process = win32api.GetCurrentProcess()
            self.handle = win32api.DuplicateHandle(
                process,
                win32api.GetCurrentThread(),
                process,
                0,
                False,
                win32con.DUPLICATE_SAME_ACCESS,
            )
        try:
            self._poll()
        finally:
            self.handle = None

    def _poll(self):
        while (job := self.requests.get()) is not None:
            loop, future, args = job
            try:
                if self.closed.is_set():
                    raise BrokenPipeError("pipe worker closed")
                result, error = self.operation(*args), None
            except Exception as exc:  # noqa: BLE001 - surface the pipe error to the event loop
                result, error = None, exc
            try:
                loop.call_soon_threadsafe(self.complete, future, result, error)
            except RuntimeError:
                return

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.requests.put_nowait(None)
        handle = self.handle
        if handle is not None:
            # A sentinel cannot wake a pending OS read/write. This only cancels
            # synchronous I/O on the dedicated worker for this one pipe.
            import ctypes

            ctypes.windll.kernel32.CancelSynchronousIo(ctypes.c_void_p(int(handle)))


class Lines:
    def __init__(self, fd):
        self.fd = fd
        self.data = bytearray()

    def read(self):
        while True:
            pos = self.data.find(b"\n")
            if pos >= 0:
                message = bytes(self.data[: pos + 1])
                del self.data[: pos + 1]
                return message
            if len(self.data) > 65536:
                return bytes(self.data)
            chunk = os.read(self.fd, 8192)
            if not chunk:
                # Never execute a partial input record at disconnect.
                return b""
            self.data.extend(chunk)


def write_message(fd, obj):
    line = (
        json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
    )
    view = memoryview(line)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise BrokenPipeError
        view = view[n:]
