from core.action_chunk import pixel

SIZE = {"width": 960, "height": 640}


class Browser:
    """Private headless task page. The action interface exposes no DOM or script calls."""

    def __init__(self, page, root):
        self.page, self.root = page, root

    async def capture(self, path):
        await self.page.screenshot(path=self.root / path)

    async def send(self, op, value):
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
