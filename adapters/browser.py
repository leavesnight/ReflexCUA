from core.action_chunk import pixel

SIZE = {"width": 960, "height": 640}


class Browser:
    """Private headless task page. The action interface exposes no DOM or script calls."""

    def __init__(self, page, root, *, expected_url=None):
        self.page, self.root = page, root
        self.url = expected_url or page.url

    async def capture(self, path):
        self.guard()
        await self.page.screenshot(path=self.root / path)

    def guard(self):
        if (
            not self.url.startswith("file:")
            or self.page.is_closed()
            or self.page.url != self.url
            or len(self.page.context.pages) != 1
            or self.page.viewport_size != SIZE
        ):
            raise RuntimeError("task page changed")

    async def send(self, op, value):
        if op not in ("up", "keyup"):
            self.guard()
        m, k = self.page.mouse, self.page.keyboard
        match op:
            case "move" | "click":
                x, y = value
                await getattr(m, op)(pixel(x, SIZE["width"]), pixel(y, SIZE["height"]))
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
