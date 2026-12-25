import json
from queue import Full, Queue
from threading import Thread
from time import perf_counter_ns


class Trace:
    """Single producer on the executor event loop, ordered disk writer."""

    def __init__(self, root, *, capacity=4096):
        self.start = perf_counter_ns()
        self.seq = 0
        self.q = Queue(maxsize=capacity)
        self.root = root
        with (root / "clock.json").open("x", encoding="utf8") as f:
            json.dump(
                {"version": 1, "clock": "perf_counter_ns", "origin_ns": self.start}, f
            )
        self.closed = False
        self.stream = (root / "events.jsonl").open("x", encoding="utf8", buffering=1)
        self.error = None
        self.worker = Thread(target=self.write)
        self.worker.start()

    def now(self):
        return (perf_counter_ns() - self.start) / 1e6

    def emit(self, kind, source="system", **data):
        if self.closed or self.error:
            raise OSError("event writer unavailable") from self.error
        self.seq += 1
        row = dict(
            seq=self.seq, timestamp_ms=self.now(), type=kind, source=source, **data
        )
        try:
            self.q.put_nowait(row)
        except Full as exc:
            self.error = OSError("event queue overflow")
            raise self.error from exc

    def write(self):
        try:
            with self.stream as stream:
                while (row := self.q.get()) is not None:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - re-raised by close()
            self.error = e

    def close(self):
        if not self.closed:
            self.closed = True
            while self.worker.is_alive():
                try:
                    self.q.put(None, timeout=0.1)
                    break
                except Full:
                    continue
            self.worker.join()
        if self.error:
            (self.root / "INCOMPLETE").write_text(
                "event stream unavailable", encoding="utf8"
            )
            raise self.error
