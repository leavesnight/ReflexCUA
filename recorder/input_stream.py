import json
from queue import SimpleQueue
from threading import Thread
from time import perf_counter_ns


class Trace:
    """Single producer on the executor event loop, ordered disk writer."""

    def __init__(self, root):
        self.start = perf_counter_ns()
        self.seq = 0
        self.q = SimpleQueue()
        self.stream = (root / "events.jsonl").open("x", encoding="utf8")
        self.error = None
        self.worker = Thread(target=self.write)
        self.worker.start()

    def now(self):
        return (perf_counter_ns() - self.start) / 1e6

    def emit(self, kind, source="system", **data):
        self.seq += 1
        self.q.put(
            dict(
                seq=self.seq, timestamp_ms=self.now(), type=kind, source=source, **data
            )
        )

    def write(self):
        try:
            with self.stream as stream:
                while (row := self.q.get()) is not None:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - re-raised by close()
            self.error = e

    def close(self):
        self.q.put(None)
        self.worker.join()
        if self.error:
            raise self.error
