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


class History:
    def __init__(self, minimum=5, window=64):
        if not 1 <= minimum <= window:
            raise ValueError("invalid history")
        self.n = minimum
        self.samples = deque(maxlen=window)

    def add(self, low_ms, planner_ms, needed):
        if (
            not all(isfinite(t) and t >= 0 for t in (low_ms, planner_ms))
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
        w = median(t for t, _, _ in self.samples)
        p = sorted(t for _, t, _ in self.samples)[ceil(0.9 * len(self.samples)) - 1]
        return Schedule("parallel", max(0, w - p), "high rate")
