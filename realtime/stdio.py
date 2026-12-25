"""Keep dedicated bridge pipe I/O outside the executor and its shutdown path."""

import asyncio
import json
import os
from queue import Queue
from threading import Thread


class PipeWorker:
    """One blocking operation at a time. No buffered Python stream locks on exit."""

    def __init__(self, operation):
        self.operation = operation
        self.requests = Queue(maxsize=2)
        self.thread = Thread(target=self.work, daemon=True)
        self.thread.start()

    async def __call__(self, *args):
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
        while (job := self.requests.get()) is not None:
            loop, future, args = job
            try:
                result, error = self.operation(*args), None
            except Exception as exc:  # noqa: BLE001 - surface the pipe error to the event loop
                result, error = None, exc
            try:
                loop.call_soon_threadsafe(self.complete, future, result, error)
            except RuntimeError:
                return

    def close(self):
        self.requests.put_nowait(None)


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
