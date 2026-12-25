import asyncio

from playwright.async_api import Error as PlaywrightError

from adapters.base import point

SIZE = {"width": 960, "height": 640}


class Browser:
    """Private headless task page. The action interface exposes no DOM or script calls."""

    size = (SIZE["width"], SIZE["height"])

    def __init__(self, page, root, *, expected_url=None, trace=None, viewport=None):
        self.page, self.root = page, root
        self.url = expected_url or page.url
        self.trace = trace
        self.viewport = dict(viewport or SIZE)
        self.size = (self.viewport["width"], self.viewport["height"])

    async def capture(self, path):
        self.guard()
        try:
            await self.page.screenshot(path=self.root / path)
        except PlaywrightError as exc:
            # A new renderer can lack a composited surface on the first grab.
            # Retry only this read before any input and within the original deadline.
            if (
                path != "frames/0001.png"
                or "Page.captureScreenshot): Unable to capture screenshot"
                not in str(exc)
            ):
                raise
            if self.trace:
                self.trace.emit("capture_retry", frame_id=1, reason="initial_surface")
            await asyncio.sleep(0.1)
            self.guard()
            await self.page.screenshot(path=self.root / path)

    def guard(self):
        if (
            not self.url.startswith("file:")
            or self.page.is_closed()
            or self.page.url != self.url
            or len(self.page.context.pages) != 1
            or self.page.viewport_size != self.viewport
        ):
            raise RuntimeError("task page changed")

    async def send(self, op, value):
        if op not in ("up", "keyup"):
            self.guard()
        m, k = self.page.mouse, self.page.keyboard
        match op:
            case "move" | "click":
                await getattr(m, op)(*point(value, self.size))
            case "down" | "up":
                await getattr(m, op)(button=value)
            case "wheel":
                await m.wheel(*value)
            case "keydown" | "keyup":
                await getattr(k, op[3:])(value)
            case "type":
                # UTF-8 composition is local to this page. No global clipboard.
                await k.insert_text(value)
            case "hotkey":
                await k.press(value)
            case _:
                raise ValueError(op)
