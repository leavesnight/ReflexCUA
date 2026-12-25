import json
import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from playwright.async_api import async_playwright

from benchmarks.vision import measure, review_counts
from inference.screens import envelope
from recorder.todo_compare import build
from tasks.todo.verify import verify
from visual import run


@skipUnless(os.getenv("REFLEX_TODO_TEST") == "1", "pinned TodoMVC assets and Chromium")
class Surface(IsolatedAsyncioTestCase):
    async def test_benchmark_terminal_separates_actions_from_end_and_resets(self):
        with (
            patch("builtins.print") as transcript,
            patch(
                "inference.screens.read_command",
                side_effect=["K next", "END", "END"] * 2,
            ),
        ):
            result = await measure(None, 8080, 37, 2, driver="terminal")
        self.assertEqual(result["driver"], "terminal")
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["passed"], 0)
        self.assertEqual(result["external_actions"], 2)
        self.assertEqual(result["external_decisions"], 6)
        self.assertEqual(result["local_actions"], 0)
        self.assertEqual(result["reviewer_actions"], 0)
        self.assertEqual(result["revision_seen"], 2)
        self.assertEqual([r["seed"] for r in result["results"]], [37, 38])
        shown = [json.loads(call.args[0]) for call in transcript.call_args_list[1:]]
        self.assertEqual([r["next_sequence"] for r in shown], [1, 2, 3] * 2)
        self.assertNotEqual(shown[0]["png"], shown[3]["png"])
        for view in shown:
            self.assertFalse(Path(view["png"]).exists())
            self.assertNotIn("result", view)

    async def test_review_preempts_repeat_and_resets_at_new_goal(self):
        primary, reviews = [], []

        async def local(view):
            primary.append(view["next_sequence"])
            return envelope(view, "K next" if view["plan_id"] == 1 else "END")

        async def check(view):
            reviews.append(view)
            return envelope(view, "K previous" if len(reviews) == 1 else "END")

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                executable_path=os.getenv("REFLEX_CHROME")
            )
            try:
                result = await run(
                    browser,
                    root,
                    8,
                    local,
                    driver="local",
                    model="test",
                    reviewer=check,
                )
            finally:
                await browser.close()
        self.assertFalse(result["passed"])
        self.assertEqual(primary, [1, 2, 3, 5])
        self.assertEqual([s["next_sequence"] for s in reviews], [3, 4, 5])
        self.assertEqual(reviews[-1]["previous_commands"], [])
        self.assertTrue(
            all("result" not in view and "passed" not in view for view in reviews)
        )
        self.assertEqual(
            review_counts(root),
            {
                "local_actions": 2,
                "external_actions": 0,
                "external_decisions": 0,
                "reviewer_actions": 1,
                "reviewer_decisions": 3,
                "end_reviews": 1,
                "repeat_reviews": 1,
            },
        )
        events = root / "events.jsonl"
        rows = [json.loads(line) for line in events.read_text("utf8").splitlines()]
        first = next(e for e in rows if e.get("reviewer"))
        first["trigger"] = None
        events.write_text("".join(json.dumps(e) + "\n" for e in rows), "utf8")
        with self.assertRaisesRegex(ValueError, "invalid reviewer handoff"):
            verify(root)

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
                triple = tmp / "triple.html"
                build(left, right, triple, ["first", "second", "third"], third=left)
                await page.goto(triple.as_uri())
                self.assertEqual(
                    await page.locator("section h2").all_text_contents(),
                    ["first", "second", "third"],
                )
                self.assertTrue(
                    await page.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth"
                    )
                )
                self.assertEqual(issues, [])
                m = right / "manifest.json"
                meta = json.loads(m.read_text("utf8"))
                m.write_text(json.dumps({**meta, "seed": 8}), "utf8")
                with self.assertRaisesRegex(ValueError, "different evaluation"):
                    build(left, right, tmp / "invalid.html")
                with self.assertRaisesRegex(ValueError, "different evaluation"):
                    build(left, left, tmp / "invalid-third.html", third=right)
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
                events = root / "events.jsonl"
                original = events.read_text("utf8")
                changed = [json.loads(s) for s in original.splitlines()]
                goal = next(r for r in changed if r["type"] == "goal")
                goal["frame_id"] += 1
                events.write_text(
                    "".join(json.dumps(r) + "\n" for r in changed), "utf8"
                )
                with self.assertRaisesRegex(ValueError, "checkpoint mismatch"):
                    verify(root)
                events.write_text(original, "utf8")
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
