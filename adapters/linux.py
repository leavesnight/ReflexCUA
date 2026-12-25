"""Launch an isolated X server. Never send input to the login display."""

import asyncio
import os
import secrets
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from PIL import Image
from Xlib import X, display
from Xlib.ext import xtest
from Xlib.xauth import Xauthority


class Linux:
    def __init__(self, d, window):
        self.d, self.window = d, window

    def guard(self):
        if (
            self.window.get_attributes().map_state != X.IsViewable
            or self.d.get_input_focus().focus != self.window
        ):
            raise RuntimeError("lost virtual display focus")

    def image(self):
        self.guard()
        raw = self.window.get_image(0, 0, 800, 500, X.ZPixmap, 0xFFFFFFFF)
        return Image.frombytes("RGB", (800, 500), raw.data, "raw", "BGRX")

    def click(self, x, y):
        self.guard()
        xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
        xtest.fake_input(self.d, X.ButtonPress, 1)
        xtest.fake_input(self.d, X.ButtonRelease, 1)
        self.d.sync()


def connect(addr, cookie):
    """Open a dedicated connection with the private server's Xauthority cookie."""
    previous = os.environ.get("XAUTHORITY")
    os.environ["XAUTHORITY"] = str(cookie)
    try:
        return display.Display(addr)
    finally:
        if previous is None:
            os.environ.pop("XAUTHORITY")
        else:
            os.environ["XAUTHORITY"] = previous


@asynccontextmanager
async def private_display(width, height):
    server = shutil.which("Xvfb")
    if not server:
        raise RuntimeError("Xvfb required on PATH")
    with tempfile.TemporaryDirectory() as tmp:
        cookie = Path(tmp) / "Xauthority"
        cookie.touch(mode=0o600)
        number = 10000 + secrets.randbelow(20000)
        addr = f":{number}"
        env = {**os.environ, "DISPLAY": addr, "XAUTHORITY": str(cookie)}
        auth = await asyncio.create_subprocess_exec(
            "xauth", "-q", stdin=asyncio.subprocess.PIPE, env=env
        )
        await auth.communicate(f"add {addr} . {secrets.token_hex(16)}\n".encode())
        if auth.returncode or not Xauthority(str(cookie)).entries:
            raise RuntimeError("xauth failed")
        x = await asyncio.create_subprocess_exec(
            server,
            addr,
            "-screen",
            "0",
            f"{width}x{height}x24",
            "-auth",
            str(cookie),
            "-nolisten",
            "tcp",
            env=env,
        )
        d = None
        try:
            for _ in range(100):
                await asyncio.sleep(0.04)
                if x.returncode is not None:
                    raise RuntimeError("Xvfb exited")
                if Path(f"/tmp/.X11-unix/X{number}").exists():
                    break
            d = connect(addr, cookie)
            yield d, env
        finally:
            if d is not None:
                d.close()
            await shutdown(x)


async def shutdown(child):
    if child.returncode is None:
        try:
            child.terminate()
            await asyncio.wait_for(child.wait(), 3)
        except TimeoutError:
            child.kill()
            await child.wait()
        except ProcessLookupError:
            await child.wait()


@asynccontextmanager
async def launch(argv):
    async with private_display(800, 500) as (d, env):
        title = "Reflex" + secrets.token_hex(8)
        task = await asyncio.create_subprocess_exec(*argv, title, env=env)
        try:
            for _ in range(100):
                await asyncio.sleep(0.05)
                for win in d.screen().root.query_tree().children:
                    if (
                        win.get_wm_name() == title
                        and win.get_attributes().map_state == X.IsViewable
                    ):
                        win.set_input_focus(X.RevertToParent, X.CurrentTime)
                        d.sync()
                        await asyncio.sleep(0.12)
                        yield Linux(d, win)
                        return
            raise TimeoutError("no X11 task window")
        finally:
            await shutdown(task)
