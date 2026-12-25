import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from playwright.async_api import async_playwright

from recorder.review import render
from rename import run


@skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "opt-in offline Chromium")
class Review(IsolatedAsyncioTestCase):
    async def test_self_contained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    await run(browser, root / "recover")
                    await run(browser, root / "pause", "wait-stop")
                    path = root / "timeline.html"
                    count = render([root / "recover", root / "pause"], path)
                    self.assertEqual(count, 2)
                    page = await browser.new_page(offline=True)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(error))
                    await page.goto(path.as_uri())
                    await page.get_by_label("下一步").click(timeout=3000)
                    self.assertTrue(await page.locator("#marker").is_visible())
                    await page.get_by_role("button", name="动作后").click()
                    self.assertFalse(await page.locator("#marker").is_visible())
                    await page.keyboard.press("ArrowRight")
                    self.assertIn("恢复", await page.locator("#info").inner_text())
                    await page.locator("#episode").select_option(value="1")
                    await page.get_by_role("button", name="定位打断").click(
                        timeout=3000
                    )
                    self.assertIn("停止", await page.locator("#action").inner_text())
                    self.assertFalse(await page.locator("#trail").is_visible())
                    self.assertIn(
                        "提交 0 次", await page.locator("#score").inner_text()
                    )
                    await page.set_viewport_size({"width": 360, "height": 760})
                    self.assertTrue(
                        await page.evaluate(
                            "document.documentElement.scrollWidth<=innerWidth"
                        )
                    )
                    self.assertTrue(
                        await page.locator("#frame").evaluate(
                            "img=>img.naturalWidth===960"
                        )
                    )
                    self.assertFalse(errors)
                finally:
                    await browser.close()
