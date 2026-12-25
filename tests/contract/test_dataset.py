import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from zipfile import ZipFile

from playwright.async_api import async_playwright

from core.action_chunk import QUOTE, Slice
from core.executor import Executor
from core.session import Session
from recorder.dataset import build, verify_archive
from recorder.evidence import check_events
from recorder.input_stream import Trace
from rename import run


class Device:
    async def capture(self, path):
        pass

    async def send(self, op, value):
        pass


class Evidence(IsolatedAsyncioTestCase):
    async def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = Trace(root)
            ex = Executor(Device(), trace)
            session = Session(ex)
            try:
                await ex.observe()
                await ex.step(1, 1, [Slice(0, "type", "1")])
                await session.close()
            finally:
                trace.close()
            rows = [
                json.loads(s)
                for s in (root / "events.jsonl").read_text("utf8").splitlines()
            ]
            check_events(rows, QUOTE)
            for k, key, val in [
                ("ack", "source", "human"),
                ("ack", "action_id", "2.1"),
                ("dispatch", "plan_id", 0),
                ("dispatch", "value", "5"),
                ("prediction", "frame_id", 2),
                ("frame", "seq", 2),
                ("frame", "path", "../other"),
                ("chunk_end", "post_frame_id", 1),
                ("closed", "timestamp_ms", -1),
            ]:
                bad = deepcopy(rows)
                next(r for r in bad if r["type"] == k)[key] = val
                with self.subTest(k=k, key=key), self.assertRaises(ValueError):
                    check_events(bad, QUOTE)
            with self.assertRaises(ValueError):
                check_events(rows[:-1], QUOTE)
            target = root / "result.zip"
            with self.assertRaises(ValueError):
                build([root], target)
            self.assertFalse(target.exists())

    async def test_trace_failure_still_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = Trace(root)
            ex = Executor(Device(), trace)
            await ex.observe()
            await ex.step(1, 1, [Slice(0, "down", "left")])
            trace.error = OSError("storage")
            with self.assertRaises((OSError, ExceptionGroup)):
                await Session(ex).interrupt("stop")
            self.assertFalse(ex.held)
            self.assertTrue(ex.stop.is_set())
            with self.assertRaises(OSError):
                trace.close()
            self.assertTrue((root / "INCOMPLETE").exists())

    @skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "opt-in offline Chromium")
    async def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = Path(tmp)
            root = batch / "recover"
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    await run(browser, root)
                    await run(browser, batch / "locked", case="locked")
                finally:
                    await browser.close()
            z = batch / "set.zip"
            summary = build([batch, root], z)
            self.assertEqual(summary["episodes"], 2)
            self.assertEqual(summary["samples"], 4)
            self.assertEqual(verify_archive(z), summary)
            self.assertEqual(summary["mode"], "fixture")
            with self.assertRaisesRegex(ValueError, "independent GUI audit"):
                verify_archive(z, require_gui_only=True)
            original = (root / "manifest.json").read_bytes()
            for false_mode in ("assisted", "gui_only", "unknown"):
                fake = {**json.loads(original), "mode": false_mode}
                (root / "manifest.json").write_text(json.dumps(fake), encoding="utf8")
                with self.assertRaises(ValueError):
                    build([root], batch / "forged.zip")
                self.assertFalse((batch / "forged.zip").exists())
            (root / "manifest.json").write_bytes(original)
            with ZipFile(z) as archive:
                data = [
                    json.loads(line)
                    for line in archive.read("agent.jsonl").splitlines()
                ]
                self.assertEqual([s["chunk_id"] for s in data], [4, 5, 6, 7])
                self.assertNotIn("Escape", str(data))
                self.assertTrue(
                    all(
                        s["input"]["available_ms"] <= s["input"]["prediction_ms"]
                        for s in data
                    )
                )
                self.assertNotIn("events.jsonl", archive.namelist())
            with self.assertRaises(FileExistsError):
                build([root], z)
            (root / "artifacts" / "receipt.json").write_text("{}", encoding="utf8")
            with self.assertRaises(ValueError):
                build([root], batch / "bad.zip")
            self.assertFalse((batch / "bad.zip").exists())
            with ZipFile(z, "a") as archive:
                archive.writestr("extra.txt", "unused")
            with self.assertRaises(ValueError):
                verify_archive(z)
