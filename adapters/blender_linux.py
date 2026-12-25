"""A single factory-default Blender window on a fresh X server. No Python console."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from Xlib import XK, X
from Xlib.ext import xtest

from adapters.base import point
from adapters.linux import connect, private_display, shutdown
from core.action_chunk import BLENDER, MATERIAL

SIZE = (1280, 800)


def owner(display, window):
    pid = window.get_full_property(
        display.intern_atom("_NET_WM_PID"), X.AnyPropertyType
    )
    return int(pid.value[0]) if pid is not None else None


class Viewport:
    size = SIZE
    hotkeys = BLENDER.hotkeys

    def __init__(self, d, window, pid, root):
        self.d, self.win, self.pid, self.root = d, window, pid, root
        self.last = None

    def guard(self):
        g = self.win.get_geometry()
        if (
            owner(self.d, self.win) != self.pid
            or self.win.get_attributes().map_state != X.IsViewable
            or self.d.get_input_focus().focus != self.win
            or (g.x, g.y, g.width, g.height) != (0, 0, *SIZE)
        ):
            raise RuntimeError("private Blender surface changed")

    def image(self):
        self.guard()
        raw = self.win.get_image(0, 0, *SIZE, X.ZPixmap, 0xFFFFFFFF)
        return Image.frombytes("RGB", SIZE, raw.data, "raw", "BGRX")

    def middle_is_up(self):
        self.guard()
        return not self.win.query_pointer().mask & X.Button2Mask

    async def capture(self, path):
        self.last = self.image()
        await asyncio.to_thread(self.last.save, self.root / path)

    async def send(self, op, value):
        if op != "up":
            self.guard()
        if op == "move":
            x, y = point(value, self.size)
            if not (140 <= x <= 880 and 150 <= y <= 590):
                raise ValueError("outside 3D viewport")
            xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
        elif op in ("down", "up") and value == "middle":
            xtest.fake_input(
                self.d, X.ButtonPress if op == "down" else X.ButtonRelease, 2
            )
        elif op == "hotkey" and value in self.hotkeys:
            names = ["Control_L", "z"] if value == "Control+z" else [value]
            codes = [
                self.d.keysym_to_keycode(XK.string_to_keysym(name)) for name in names
            ]
            if not all(codes):
                raise RuntimeError("key not mapped")
            for code in codes:
                xtest.fake_input(self.d, X.KeyPress, code)
            for code in reversed(codes):
                xtest.fake_input(self.d, X.KeyRelease, code)
        else:
            raise ValueError("unsupported Blender input")
        self.d.sync()
        if op == "hotkey":
            await asyncio.sleep(0.18)


class MaterialViewport(Viewport):
    """Only the approved viewport, material tab, swatch and wheel points."""

    hotkeys = MATERIAL.hotkeys

    async def send(self, op, value):
        from tasks.blender.material import APPROVED, click_allowed

        self.guard()
        if op == "hotkey":
            return await super().send(op, value)
        if op not in ("move", "click"):
            raise ValueError("unsupported material control")
        px = point(value, SIZE)
        if px not in APPROVED:
            raise ValueError("outside material task")
        if op == "move":
            xtest.fake_input(self.d, X.MotionNotify, x=px[0], y=px[1])
        else:
            ptr = self.win.query_pointer()
            if (ptr.win_x, ptr.win_y) != px or not click_allowed(self.image(), px):
                raise RuntimeError("material target changed")
            xtest.fake_input(self.d, X.ButtonPress, 1)
            xtest.fake_input(self.d, X.ButtonRelease, 1)
        self.d.sync()

    def released(self):
        self.guard()
        return not self.win.query_pointer().mask & (
            X.Button1Mask | X.Button2Mask | X.Button3Mask
        )


@asynccontextmanager
async def isolated_blender(exe, root, *, material=False, separate_capture=False):
    exe = Path(exe).expanduser().resolve(strict=True)
    if exe.name != "blender" or not os.access(exe, os.X_OK):
        raise ValueError("specify the Blender executable")
    async with private_display(*SIZE) as (d, env):
        with TemporaryDirectory() as tmp:
            env = {k: env[k] for k in ("PATH", "DISPLAY", "XAUTHORITY")}
            env.update(
                HOME=tmp,
                TMPDIR=tmp,
                LIBGL_ALWAYS_SOFTWARE="1",
                LANG="C.UTF-8",
                XDG_CONFIG_HOME=tmp + "/config",
                XDG_CACHE_HOME=tmp + "/cache",
                LP_NUM_THREADS="4",
            )
            task = await asyncio.create_subprocess_exec(
                str(exe),
                "--factory-startup",
                "--disable-autoexec",
                "-noaudio",
                "-t",
                "4",
                "-p",
                "0",
                "0",
                str(SIZE[0]),
                str(SIZE[1]),
                cwd=tmp,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
            )
            try:
                for _ in range(500):
                    await asyncio.sleep(0.1)
                    if task.returncode is not None:
                        raise RuntimeError(f"Blender exited {task.returncode}")
                    for win in d.screen().root.query_tree().children:
                        if (
                            owner(d, win) == task.pid
                            and win.get_attributes().map_state == X.IsViewable
                            and "blender" in str(win.get_wm_class()).lower()
                        ):
                            win.set_input_focus(X.RevertToParent, X.CurrentTime)
                            d.sync()
                            adapter = (MaterialViewport if material else Viewport)(
                                d, win, task.pid, root
                            )
                            await asyncio.sleep(1)
                            if separate_capture:
                                other = connect(env["DISPLAY"], env["XAUTHORITY"])
                                try:
                                    adapter.observer = Viewport(
                                        other,
                                        other.create_resource_object("window", win.id),
                                        task.pid,
                                        root,
                                    )
                                    yield adapter
                                finally:
                                    other.close()
                            else:
                                yield adapter
                            return
                raise TimeoutError("Blender window unavailable")
            finally:
                await shutdown(task)
