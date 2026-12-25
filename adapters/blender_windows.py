"""Restricted pointer messages on a disposable, non-interactive Blender desktop."""

import asyncio
import ctypes
import os
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import win32con as wc
import win32event
import win32gui as gui
import win32process as proc

from adapters.base import ImmediateInput, point
from adapters.windows import capture_client, private_process
from tasks.blender.stretch import DRAG, SIZE, allowed, ready


def environment(exe, tmp):
    env = {
        k: os.environ[k]
        for k in (
            "SystemRoot",
            "WINDIR",
            "PROGRAMDATA",
            "ProgramFiles",
            "COMSPEC",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
        )
        if k in os.environ
    }
    env.update(
        PATH=os.pathsep.join(
            (
                str(exe.parent),
                os.path.join(os.environ["WINDIR"], "System32"),
                os.environ["WINDIR"],
            )
        ),
        USERPROFILE=tmp,
        TEMP=tmp,
        TMP=tmp,
        APPDATA=tmp,
        LOCALAPPDATA=tmp,
    )
    for name in ("RESOURCES", "CONFIG", "SCRIPTS", "EXTENSIONS", "DATAFILES"):
        env["BLENDER_USER_" + name] = str(Path(tmp) / name.lower())
    return env


class PrivateViewport(ImmediateInput):
    size = SIZE

    def __init__(self, hwnd, pid, root):
        self.hwnd, self.pid, self.root = hwnd, pid, root
        self.last = None
        self.pointer = None
        self.pressed = False
        self.drag_until = 0

    def guard(self):
        h = self.hwnd
        if (
            not gui.IsWindow(h)
            or proc.GetWindowThreadProcessId(h)[1] != self.pid
            or not gui.IsWindowVisible(h)
            or gui.GetClassName(h) != "GHOST_WindowClass"
            or gui.GetClientRect(h) != (0, 0, *SIZE)
            or ctypes.windll.user32.IsHungAppWindow(ctypes.c_void_p(h))
        ):
            raise RuntimeError("private Blender surface changed or hung")

    def image(self):
        self.guard()
        return capture_client(self.hwnd, SIZE)

    async def capture(self, path):
        self.drag_until = 0
        self.last = self.image()
        await asyncio.to_thread(self.last.save, self.root / path)

    def prepare_drag(self):
        # Check the surface before starting the short input deadline. Only the
        # very next gesture may use this observation, on this private window.
        if not ready(self.image()) or not ready(self.last) or self.pressed:
            raise RuntimeError("scale handle not visible")
        self.drag_until = monotonic() + 0.1

    def move(self, xy):
        self.pointer = xy
        gui.PostMessage(
            self.hwnd,
            wc.WM_MOUSEMOVE,
            wc.MK_LBUTTON if self.pressed else 0,
            (xy[1] << 16) | xy[0],
        )

    def button(self, down):
        x, y = self.pointer
        gui.PostMessage(
            self.hwnd,
            wc.WM_LBUTTONDOWN if down else wc.WM_LBUTTONUP,
            int(down),
            (y << 16) | x,
        )
        self.pressed = down

    def send_now(self, op, value):
        self.guard()
        if op == "click" and not self.pressed:
            self.drag_until = 0
            xy = point(value, SIZE)
            if not allowed(self.image(), xy):
                raise RuntimeError("unrecognized Blender target")
            self.move(xy)
            self.button(True)
            try:
                self.move(xy)
            finally:
                self.button(False)
            self.move(xy)
        elif op == "move":
            xy = point(value, SIZE)
            if not self.pressed and xy == DRAG[0] and monotonic() > self.drag_until:
                self.prepare_drag()
            if xy not in DRAG or (
                not self.pressed and (xy != DRAG[0] or monotonic() > self.drag_until)
            ):
                raise ValueError("outside scale gesture")
            self.move(xy)
        elif (
            op == "down"
            and value == "left"
            and self.pointer == DRAG[0]
            and monotonic() <= self.drag_until
            and not self.pressed
        ):
            self.drag_until = 0
            # Keep motion and the press adjacent in the private window queue.
            self.move(self.pointer)
            self.button(True)
        elif op == "up" and value == "left" and self.pressed:
            self.button(False)
            self.move(self.pointer)
        else:
            raise ValueError("unsupported pointer action")


@asynccontextmanager
async def isolated(exe, root):
    exe = Path(exe).resolve(strict=True)
    if exe.name.lower() != "blender.exe" or not exe.is_file():
        raise ValueError("specify the trusted Blender executable")
    argv = [
        str(exe),
        "--factory-startup",
        "--disable-autoexec",
        "--offline-mode",
        "-noaudio",
        "-t",
        "2",
        "--gpu-backend",
        "opengl",
        "-p",
        "0",
        "0",
        *map(str, SIZE),
    ]
    dpi = ctypes.windll.user32.SetThreadDpiAwarenessContext
    dpi.argtypes = [ctypes.c_void_p]
    dpi.restype = ctypes.c_void_p
    previous = dpi(-4)
    if not previous:
        raise RuntimeError("per-monitor DPI required")
    try:
        with TemporaryDirectory() as tmp:
            async with private_process(
                argv,
                env=environment(exe, tmp),
                cwd=tmp,
                flags=subprocess.BELOW_NORMAL_PRIORITY_CLASS,
            ) as (desk, handle, pid, _):
                for _ in range(240):
                    await asyncio.sleep(0.2)
                    if win32event.WaitForSingleObject(handle, 0) == 0:
                        raise RuntimeError("private Blender exited")
                    try:
                        wins = desk.EnumDesktopWindows()
                    except gui.error:
                        continue
                    for h in wins:
                        if (
                            proc.GetWindowThreadProcessId(h)[1] == pid
                            and gui.GetClassName(h) == "GHOST_WindowClass"
                            and gui.IsWindowVisible(h)
                            and gui.GetClientRect(h) == (0, 0, *SIZE)
                        ):
                            view = PrivateViewport(int(h), pid, root)
                            yield view
                            return
                raise TimeoutError("no private Blender window")
    finally:
        dpi(previous)
