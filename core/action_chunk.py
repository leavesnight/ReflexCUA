from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Slice:
    at_ms: float
    op: str
    value: object = None


def pixel(n, size):
    if type(n) not in (int, float) or not 0 <= n <= 1000:
        raise ValueError("coordinate outside [0,1000]")
    return round(n * (size - 1) / 1000)


def validate(actions):
    if not 1 <= len(actions) <= 128:
        raise ValueError("invalid block size")
    last = 0
    for s in actions:
        if not isfinite(s.at_ms) or not last <= s.at_ms <= 1000:
            raise ValueError("invalid slice time")
        last = s.at_ms
        v = s.value
        match s.op:
            case "move" | "click":
                if type(v) not in (list, tuple) or len(v) != 2:
                    raise ValueError("coordinates required")
                x, y = v
                pixel(x, 1001)
                pixel(y, 1001)
                if s.op == "click" and len(actions) > 1:
                    raise ValueError("click requires single step")
            case "down" | "up":
                if v not in ("left", "middle", "right"):
                    raise ValueError("invalid button")
            case "type":
                if (
                    len(actions) > 1
                    or not isinstance(v, str)
                    or not v.isascii()
                    or not v.isdigit()
                    or len(v) > 5
                ):
                    raise ValueError("quote digits only")
            case "hotkey":
                if len(actions) > 1 or v not in (
                    "Tab",
                    "Shift+Tab",
                    "Control+a",
                    "Enter",
                ):
                    raise ValueError("invalid key")
            case _:
                raise ValueError("unsupported operation")
