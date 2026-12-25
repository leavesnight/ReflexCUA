import json
import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from playwright.async_api import async_playwright

from inference.screens import envelope
from recorder.todo_compare import build
from tasks.todo.verify import verify
from visual import run


@skipUnless(os.getenv("REFLEX_TODO_TEST") == "1", "pinned TodoMVC assets and Chromium")
class Surface(IsolatedAsyncioTestCase):
    async def test_offline_viewer_checks_pair_and_escapes_labels(self):
        async def stop(view):
            return envelope(view, "END")

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                left, right = tmp / "left", tmp / "right"
                await run(browser, left, 7, stop, driver="terminal")
                await run(browser, right, 7, stop, driver="pipe")
                report = tmp / "report.html"
                build(left, right, report, ["</script>", "second"])
                page = await browser.new_page(
                    offline=True, viewport={"width": 375, "height": 810}
                )
                issues = []
                page.on("pageerror", lambda e: issues.append(str(e)))
                await page.goto(report.as_uri())
                self.assertEqual(
                    await page.locator("section h2").all_text_contents(),
                    ["</script>", "second"],
                )
                await page.locator("#change").click(timeout=2000)
                self.assertEqual(
                    await page.locator("#change").get_attribute("aria-pressed"), "true"
                )
                self.assertTrue(
                    await page.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth"
                    )
                )
                self.assertTrue(
                    await page.evaluate(
                        "Array.from(document.images).every(i=>i.naturalWidth===960)"
                    )
                )
                self.assertEqual(issues, [])
                m = right / "manifest.json"
                meta = json.loads(m.read_text("utf8"))
                m.write_text(json.dumps({**meta, "seed": 8}), "utf8")
                with self.assertRaisesRegex(ValueError, "different evaluation"):
                    build(left, right, tmp / "invalid.html")
            finally:
                await browser.close()

    async def test_false_end_is_not_success_and_does_not_leak_feedback(self):
        seen = []

        async def premature(view):
            seen.append(view)
            return envelope(view, "END")

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                root = Path(tmp) / "attempt"
                outcome = await run(browser, root, 18, premature, driver="pipe")
                self.assertFalse(outcome["passed"])
                self.assertEqual([t["actions"] for t in outcome["turns"]], [0, 0])
                self.assertEqual([obs["plan_id"] for obs in seen], [1, 2])
                self.assertTrue(
                    all("result" not in obs and "passed" not in obs for obs in seen)
                )
                self.assertNotIn(seen[1]["goal"], json.dumps(seen[0]))
                self.assertEqual(verify(root), outcome)
                data = json.loads((root / "receipts.json").read_text("utf8"))
                data[0]["result"]["draft"] = "tampered"
                (root / "receipts.json").write_text(json.dumps(data), "utf8")
                with self.assertRaisesRegex(ValueError, "checkpoint mismatch"):
                    verify(root)
            finally:
                await browser.close()

    async def test_stale_request_and_supervisor_injection_stop_before_input(self):
        async def stale(view):
            if view["next_sequence"] == 1:
                return envelope(view, "W 1")
            return envelope({**view, "frame_id": 1}, "C 500 500")

        async def forged(_view):
            return {"resume": "continue"}

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                for driver, count in ((stale, 1), (forged, 0)):
                    root = Path(tmp) / driver.__name__
                    result = await run(browser, root, 19, driver, driver="pipe")
                    self.assertFalse(result["passed"])
                    self.assertEqual(result["actions"], count)
                    self.assertEqual(result["turns"][0]["reason"], "rejected")
                    self.assertNotIn(
                        '"op": "click"', (root / "events.jsonl").read_text("utf8")
                    )
            finally:
                await browser.close()
