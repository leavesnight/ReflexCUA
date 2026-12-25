"""Physical surface owned by one trusted executor. Lifecycle belongs to reset/close."""

from typing import Protocol, runtime_checkable

from core.action_chunk import pixel


@runtime_checkable
class DesktopAdapter(Protocol):
    size: tuple[int, int]

    async def capture(self, path: str) -> None: ...

    async def send(self, op: str, value: object) -> None: ...


class ImmediateInput:
    """Opt in only for synchronous, same-thread input such as Win32 PostMessage."""

    def send_now(self, op: str, value: object) -> None:
        raise NotImplementedError

    async def send(self, op: str, value: object) -> None:
        self.send_now(op, value)


def point(coords, size):
    """Pixel address used by both the input API and its audit record."""
    if len(size) != 2 or any(type(n) is not int or n <= 0 for n in size):
        raise ValueError("invalid surface")
    return tuple(pixel(p, n) for p, n in zip(coords, size, strict=True))
