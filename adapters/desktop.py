import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from adapters.base import point


class Desktop:
    size = (800, 500)

    def __init__(self, device, root):
        self.device, self.root = device, root

    async def capture(self, path):
        self.last = self.device.image()
        await asyncio.to_thread(self.last.save, self.root / path)

    async def send(self, op, value):
        if sys.platform == "win32" and op == "type" and value in tuple("12345678"):
            self.device.key(value)
        elif sys.platform == "linux" and op == "click":
            self.device.click(*point(value, self.size))
        else:
            raise ValueError("invalid Beacon input")
        await asyncio.sleep(0.07)


@asynccontextmanager
async def isolated(root, seed):
    if sys.platform == "win32":
        from adapters.windows import launch
    elif sys.platform == "linux":
        from adapters.linux import launch
    else:
        raise RuntimeError("no isolated desktop for this OS")
    target = Path(__file__).resolve().parents[1] / "tasks/beacon/window.py"
    # The Windows venv launcher spawns a second PID. Start the base interpreter
    # directly for this stdlib-only target so PID checks cover its real window.
    interpreter = sys._base_executable if sys.platform == "win32" else sys.executable
    async with launch(
        [interpreter, "-I", str(target), str(root / "receipt.json"), str(seed)]
    ) as device:
        yield Desktop(device, root)
