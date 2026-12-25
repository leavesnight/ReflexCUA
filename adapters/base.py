"""Physical surface owned by one trusted executor. Lifecycle belongs to reset/close."""

from typing import Protocol, runtime_checkable

from core.action_chunk import pixel


@runtime_checkable
class DesktopAdapter(Protocol):
    size: tuple[int, int]

    async def capture(self, path: str) -> None: ...

    async def send(self, op: str, value: object) -> None: ...


def point(coords, size):
    """Pixel address used by both the input API and its audit record."""
    if len(size) != 2 or any(type(n) is not int or n <= 0 for n in size):
        raise ValueError("invalid surface")
    return tuple(pixel(p, n) for p, n in zip(coords, size, strict=True))
