"""Four monotonic timestamps per ping. Never extrapolate outside measured coverage."""

import itertools
import json
import sys
from dataclasses import asdict, dataclass
from statistics import median
from time import perf_counter_ns


@dataclass(frozen=True)
class Ping:
    host_send: int
    guest_receive: int
    guest_send: int
    host_receive: int

    def __post_init__(self):
        if (
            any(type(n) is not int or n < 0 for n in asdict(self).values())
            or self.host_send > self.host_receive
            or self.guest_receive > self.guest_send
            or self.rtt < 0
        ):
            raise ValueError("invalid timestamps")

    @property
    def rtt(self):
        return (self.host_receive - self.host_send) - (
            self.guest_send - self.guest_receive
        )

    @property
    def guest(self):
        return (self.guest_send + self.guest_receive) // 2

    @property
    def offset(self):
        return (self.host_send + self.host_receive) // 2 - self.guest


@dataclass(frozen=True)
class Mapping:
    start_ns: int
    end_ns: int
    anchor_ns: int
    offset_ns: int
    drift_ppm: float | None
    error_ms: float
    retained: int
    total: int

    def to_host(self, guest_ns, *, limit_ms=5):
        if (
            not self.start_ns <= guest_ns <= self.end_ns
            or self.error_ms > limit_ms
            or self.retained < 5
        ):
            return None
        return (
            guest_ns
            + self.offset_ns
            + round((guest_ns - self.anchor_ns) * (self.drift_ppm or 0) / 1e6)
        )


def estimate(pings):
    if len(pings) < 5 or any(
        p.guest <= q.guest or p.host_send < q.host_receive
        for q, p in itertools.pairwise(pings)
    ):
        raise ValueError("need at least five ordered probes")
    cap = max(2e6, 3 * median(s.rtt for s in pings))
    clean = [p for p in pings if p.rtt <= cap]
    if len(clean) < 5:
        raise ValueError("insufficient reliable probes")
    start, end = clean[0].guest, clean[-1].guest
    anchor = (start + end) // 2
    slope = None
    if end - start >= 5_000_000_000:
        # Use widely spaced pairs so scheduler jitter does not dominate drift.
        slopes = [
            (b.offset - a.offset) / (b.guest - a.guest)
            for a in clean
            for b in clean
            if b.guest - a.guest >= (end - start) / 2
        ]
        slope = median(slopes)
    offset = round(median(p.offset - (p.guest - anchor) * (slope or 0) for p in clean))
    error = max(
        abs(p.offset - offset - (p.guest - anchor) * (slope or 0)) + p.rtt / 2
        for p in clean
    )
    return Mapping(
        start,
        end,
        anchor,
        offset,
        None if slope is None else slope * 1e6,
        error / 1e6,
        len(clean),
        len(pings),
    )


def document(pings):
    return {
        "version": 1,
        "units": "ns",
        "clock": "perf_counter_ns",
        "direction": "guest_to_host",
        "mapping": asdict(estimate(pings)),
        "samples": [asdict(p) for p in pings],
    }


def respond():
    for i, line in enumerate(sys.stdin):
        arrived = perf_counter_ns()
        if line != f"{i}\n":
            raise ValueError("unexpected probe")
        print(json.dumps([i, arrived, perf_counter_ns()]), flush=True)


if __name__ == "__main__":
    respond()
