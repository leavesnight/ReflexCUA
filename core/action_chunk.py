from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class ActionPolicy:
    """A task owner chooses the input alphabet. It is never set by a request."""

    texts: tuple[str, ...] = ()
    hotkeys: tuple[str, ...] = ("Tab", "Shift+Tab", "Control+a", "Enter")
    held_keys: tuple[str, ...] = ()
    quote_digits: bool = True
    scroll: bool = False


QUOTE = ActionPolicy()
POINTER = ActionPolicy((), (), (), False)
MATERIAL = ActionPolicy((), ("Escape", "KP_1", "KP_Add"), (), False)
BLENDER = ActionPolicy(
    (), ("Escape", "KP_1", "s", "2", "Return", "Control+z"), (), False
)
CANVAS = ActionPolicy((), (), ("Shift", "w", "a", "s", "d"), False, scroll=True)
RENAME = ActionPolicy(
    ("终稿", "测试 01"), ("F2", "Control+a", "Escape", "Enter"), (), False
)


@dataclass(frozen=True)
class Slice:
    at_ms: float
    op: str
    value: object = None


def pixel(n, size):
    if type(n) not in (int, float) or not 0 <= n <= 1000:
        raise ValueError("coordinate outside [0,1000]")
    return round(n * (size - 1) / 1000)


def validate(actions, policy=QUOTE):
    if not 1 <= len(actions) <= 128:
        raise ValueError("invalid block size")
    last = 0
    for s in actions:
        if (
            type(s.at_ms) not in (int, float)
            or not 0 <= s.at_ms <= 1000
            or not isfinite(s.at_ms)
            or s.at_ms < last
        ):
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
            case "wheel":
                if (
                    not policy.scroll
                    or type(v) not in (list, tuple)
                    or len(v) != 2
                    or any(type(n) is not int or abs(n) > 1200 for n in v)
                ):
                    raise ValueError("invalid scroll")
            case "keydown" | "keyup":
                if v not in policy.held_keys:
                    raise ValueError("invalid held key")
            case "wait":
                if len(actions) != 1 or v is not None:
                    raise ValueError("wait requires a single delay without payload")
            case "type":
                if (
                    len(actions) != 1
                    or type(v) is not str
                    or not (
                        v in policy.texts
                        or (
                            policy.quote_digits
                            and v.isascii()
                            and v.isdigit()
                            and len(v) <= 5
                        )
                    )
                ):
                    raise ValueError("text not authorized for task")
            case "hotkey":
                if len(actions) != 1 or v not in policy.hotkeys:
                    raise ValueError("invalid key")
            case _:
                raise ValueError("unsupported operation")
