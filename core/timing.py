"""Per-application look-ahead. One read-only fallback per verified operation."""

from collections import deque
from dataclasses import dataclass
from math import ceil, isfinite
from statistics import median


@dataclass(frozen=True)
class Schedule:
    mode: str
    delay_ms: float = 0
    reason: str = ""

    def __post_init__(self):
        if (
            self.mode not in ("serial", "parallel", "after_miss")
            or type(self.delay_ms) not in (int, float)
            or not isfinite(self.delay_ms)
            or self.delay_ms < 0
        ):
            raise ValueError("invalid planning schedule")


class History:
    def __init__(self, minimum=5, window=64):
        if not 1 <= minimum <= window:
            raise ValueError("invalid history")
        self.n = minimum
        self.samples = deque(maxlen=window)
        self.profile = None

    def bind(self, profile):
        """Never carry measurements across different goals, apps or backends."""
        if self.profile != profile:
            self.samples.clear()
            self.profile = profile

    def feedback(self, events, *, verified):
        """Learn only after outcome verification. Exclude cancelled L3 calls."""
        if not verified:
            self.samples.clear()
            return

        def of(kind):
            return [r for r in events if r["type"] == kind]

        starts = of("route_start")
        handback = of("handback")
        fallback = of("fallback_needed")
        successful = [r for r in of("outcome") if r["result"] == "success"]
        if (
            len(starts) != 1
            or len(handback) != 1
            or len(successful) != 1
            or bool(fallback) != (successful[0]["level"] == 3)
            or len(fallback) > 1
            or of("interrupt")
        ):
            raise ValueError("ambiguous route")
        low = (
            fallback[0]["low_ms"]
            if fallback
            else handback[0]["timestamp_ms"] - starts[0]["timestamp_ms"]
        )
        plans = [
            r["elapsed_ms"]
            for r in of("candidate")
            if r["level"] == 3 and r["tile"] is not None
        ]
        self.add(low, plans[-1] if plans else None, bool(fallback))

    def add(self, low_ms, planner_ms, needed):
        if (
            not all(
                type(t) in (int, float) and isfinite(t) and t >= 0
                for t in (
                    [low_ms, planner_ms]
                    if needed or planner_ms is not None
                    else [low_ms]
                )
            )
            or type(needed) is not bool
        ):
            raise ValueError("invalid timing")
        self.samples.append((low_ms, planner_ms, needed))

    def schedule(self, *, reversible, verified, capacity=True):
        if not (capacity and reversible and verified):
            return Schedule("serial", reason="blocked")
        if len(self.samples) < self.n:
            return Schedule("serial", reason="cold")
        rate = sum(s[2] for s in self.samples) / len(self.samples)
        if rate < 0.3:
            return Schedule("serial", reason="low rate")
        if rate < 0.65:
            return Schedule("after_miss", reason="medium rate")
        w = median(t for t, _, used in self.samples if used)
        times = sorted(t for _, t, _ in self.samples if t is not None)
        p = times[ceil(0.9 * len(times)) - 1]
        return Schedule("parallel", max(0, w - p), "high rate")
