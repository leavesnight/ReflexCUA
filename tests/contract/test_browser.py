from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from playwright.async_api import Error

from adapters.browser import SIZE, Browser

TRANSIENT = "Page.screenshot: Protocol error (Page.captureScreenshot): Unable to capture screenshot"


class Capture(IsolatedAsyncioTestCase):
    def setUp(self):
        self.page = Mock(url="file:///task", viewport_size=SIZE)
        self.page.context.pages = [self.page]
        self.page.is_closed.return_value = False
        self.trace = Mock()
        self.browser = Browser(self.page, Path("."), trace=self.trace)

    async def test_retry_only_empty_initial_compositor(self):
        self.page.screenshot = AsyncMock(side_effect=[Error(TRANSIENT), b"png"])
        await self.browser.capture("frames/0001.png")
        self.assertEqual(self.page.screenshot.await_count, 2)
        self.trace.emit.assert_called_once_with(
            "capture_retry", frame_id=1, reason="initial_surface"
        )
        for path, message in (
            ("frames/0002.png", TRANSIENT),
            ("frames/0001.png", "Page closed"),
        ):
            self.page.screenshot = AsyncMock(side_effect=Error(message))
            with self.assertRaises(Error):
                await self.browser.capture(path)
            self.assertEqual(self.page.screenshot.await_count, 1)

    async def test_target_rechecked_and_retry_limit(self):
        self.page.screenshot = AsyncMock(side_effect=Error(TRANSIENT))
        with self.assertRaises(Error):
            await self.browser.capture("frames/0001.png")
        self.assertEqual(self.page.screenshot.await_count, 2)
        self.page.is_closed.side_effect = [False, True]
        with self.assertRaises(RuntimeError):
            await self.browser.capture("frames/0001.png")
        self.assertEqual(self.page.screenshot.await_count, 3)
