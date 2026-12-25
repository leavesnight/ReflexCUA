import os
import tempfile
import wave
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, Mock

from playwright.async_api import async_playwright

from core.executor import Executor
from core.session import Session
from realtime.asr import ChineseCTC, wav_blocks
from realtime.voice import recognize
from recorder.audio import AudioTracks
from voice import run


class Audio(IsolatedAsyncioTestCase):
    def test_overlap_cut_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sink = AudioTracks(root, Mock(), ["user", "agent"])
            sink.append("user", 0, bytes(320), active=True)
            sink.append("user", 10, bytes(320), active=True)
            sink.append("agent", 5, bytes(640), played_samples=128, active=True)
            sink.append("agent", 14, bytes(32), played_samples=0)
            result = sink.close()
            self.assertEqual(result["activity_overlap_ms"], [[5, 13]])
            self.assertEqual(result["missing"], ["system"])
            with wave.open(str(root / "agent.wav")) as f:
                self.assertEqual(f.getnframes(), 128)

    async def test_transcript_and_gap(self):
        async def source(gap=False):
            yield 0, bytes(320)
            yield 170 if gap else 160, bytes(320)

        engine = Mock()
        engine.read.side_effect = ["等一下", "等一下先别点", "等一下先别点"]
        s = Session(Executor(AsyncMock(), Mock(now=Mock(return_value=7.0))))
        with tempfile.TemporaryDirectory() as tmp:
            sink = AudioTracks(Path(tmp), s.ex.log)
            result = await recognize(s, engine, source(), tracks=sink)
            self.assertEqual(sink.close()["missing"], ["user", "agent", "system"])
        self.assertTrue(s.ex.stop.is_set())
        self.assertEqual(s.epoch, 1)
        self.assertEqual(result["intent"], "pause")
        await s.resume()
        engine.read.side_effect = None
        engine.read.return_value = ""
        with self.assertRaises(ExceptionGroup):
            await recognize(s, engine, source(True), turn=2)
        self.assertTrue(s.ex.stop.is_set())

    @skipUnless(
        os.getenv("REFLEX_ASR") and os.getenv("REFLEX_BROWSER_TEST") == "1",
        "local speech model and offline page",
    )
    async def test_real_sample(self):
        folder = Path(os.environ["REFLEX_ASR"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "voice"
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    report = await run(
                        browser,
                        root,
                        ChineseCTC(folder),
                        wav_blocks(folder / "test_wavs/0.wav"),
                    )
                finally:
                    await browser.close()
            self.assertTrue(report["passed"])
            self.assertEqual(report["commits"], 0)
            self.assertTrue(report["blocked"])
            self.assertFalse(list(root.glob("*.wav")))
            self.assertNotIn("研究", (root / "events.jsonl").read_text("utf8"))
