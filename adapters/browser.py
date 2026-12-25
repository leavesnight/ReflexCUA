from core.action_chunk import pixel

SIZE = {"width": 960, "height": 640}


class Browser:
    """Private headless task page. The action interface exposes no DOM or script calls."""

    def __init__(self, page, root, *, expected_url=None):
        self.page, self.root = page, root
        self.url = expected_url or (page.url if page.url.startswith("file:") else None)

    async def capture(self, path):
        self.guard()
        await self.page.screenshot(path=self.root / path)

    def guard(self):
        if (
            not self.url
            or self.page.is_closed()
            or self.page.url != self.url
            or len(self.page.context.pages) != 1
        ):
            raise RuntimeError("task page changed")

    async def send(self, op, value):
        if op != "up":
            self.guard()
        m, k = self.page.mouse, self.page.keyboard
        match op:
            case "move" | "click":
                x, y = value
                await getattr(m, op)(pixel(x, SIZE["width"]), pixel(y, SIZE["height"]))
            case "down" | "up":
                await getattr(m, op)(button=value)
            case "type":
                await k.type(value)
            case "hotkey":
                await k.press(value)
            case _:
                raise ValueError(op)
