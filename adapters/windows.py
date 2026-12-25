"""Only the task process launched on our private, non-interactive desktop."""

import asyncio
import ctypes
import subprocess
from contextlib import asynccontextmanager
from uuid import uuid4

import win32api
import win32con as wc
import win32event
import win32gui as gui
import win32process as proc
import win32service
import win32ui
from PIL import Image


class Windows:
    def __init__(self, pid, hwnd):
        self.pid, self.hwnd = pid, hwnd

    def guard(self):
        if (
            not gui.IsWindow(self.hwnd)
            or proc.GetWindowThreadProcessId(self.hwnd)[1] != self.pid
            or gui.GetClientRect(self.hwnd) != (0, 0, 800, 500)
        ):
            raise RuntimeError("lost task window")

    def image(self):
        self.guard()
        hdc = gui.GetDC(self.hwnd)
        src = win32ui.CreateDCFromHandle(hdc)
        dc = src.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src, 800, 500)
        previous = dc.SelectObject(bmp)
        try:
            if not ctypes.windll.user32.PrintWindow(
                ctypes.c_void_p(self.hwnd), ctypes.c_void_p(dc.GetSafeHdc()), 3
            ):
                raise RuntimeError("PrintWindow failed")
            return Image.frombytes(
                "RGB", (800, 500), bmp.GetBitmapBits(True), "raw", "BGRX"
            )
        finally:
            dc.SelectObject(previous)
            gui.DeleteObject(bmp.GetHandle())
            dc.DeleteDC()
            gui.ReleaseDC(self.hwnd, hdc)

    def key(self, value):
        self.guard()
        vk = ord(value)
        bits = (win32api.MapVirtualKey(vk, 0) << 16) | 1
        gui.PostMessage(self.hwnd, wc.WM_KEYDOWN, vk, bits)
        gui.PostMessage(self.hwnd, wc.WM_KEYUP, vk, bits | 0xC0000000)


@asynccontextmanager
async def launch(argv):
    name = "Reflex" + uuid4().hex
    desk = win32service.CreateDesktop(name, 0, 0x1FF, None)
    start = proc.STARTUPINFO()
    start.lpDesktop = name
    handle = None
    try:
        handle, thread, pid, _ = proc.CreateProcess(
            None,
            subprocess.list2cmdline([*argv, name]),
            None,
            None,
            False,
            wc.CREATE_NO_WINDOW,
            None,
            None,
            start,
        )
        thread.Close()
        for _ in range(120):
            await asyncio.sleep(0.05)
            if win32event.WaitForSingleObject(handle, 0) == 0:
                raise RuntimeError("target exited")
            try:
                windows = desk.EnumDesktopWindows()
            except gui.error:
                continue
            for w in windows:
                if (
                    proc.GetWindowThreadProcessId(w)[1] != pid
                    or gui.GetWindowText(w) != name
                ):
                    continue
                children = []
                gui.EnumChildWindows(
                    w, lambda h, items: items.append(h) or True, children
                )
                for child in reversed(children):
                    if (
                        gui.GetParent(child) != w
                        and gui.GetClientRect(child) == (0, 0, 800, 500)
                        and "child" in gui.GetClassName(child).lower()
                    ):
                        await asyncio.sleep(0.12)
                        yield Windows(pid, child)
                        return
        raise TimeoutError("private canvas not ready")
    finally:
        if handle is not None:
            if win32event.WaitForSingleObject(handle, 0) != 0:
                win32api.TerminateProcess(handle, 0)
                win32event.WaitForSingleObject(handle, 2000)
            handle.Close()
        desk.CloseDesktop()
