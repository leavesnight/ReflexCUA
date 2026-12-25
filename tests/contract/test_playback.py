import asyncio
import tempfile
import wave
from pathlib import Path
from time import perf_counter
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from core.executor import Executor
from core.session import Session
from realtime.asr import wav_blocks
from realtime.playback import QUANTUM, play_reference
from realtime.speech import SpeechGate
from recorder.audio import AudioTracks


class Playback(IsolatedAsyncioTestCase):
    def setUp(self):
        self.log = Mock()
        self.log.now.side_effect = lambda: 1000 * perf_counter()
        self.session = Session(Executor(AsyncMock(), self.log))
        self.gate = SpeechGate(self.session, keep_text=False)
        self.pcm = b"\x00\x20" * 16000

    async def test_file_input_rechecks_sample_deadline_after_early_wakeup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.wav"
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes(self.pcm[:1280])
            with (
                patch("realtime.asr.perf_counter", side_effect=[0, 0, 0.025, 0.04]),
                patch("realtime.asr.asyncio.sleep", new_callable=AsyncMock) as sleep,
            ):
                self.assertEqual(
                    [block async for block in wav_blocks(path)], [(0, self.pcm[:1280])]
                )
            self.assertEqual(sleep.await_count, 2)
            self.assertAlmostEqual(sleep.await_args_list[-1].args[0], 0.015)

    async def test_underrun_does_not_emit_a_burst(self):
        with patch("realtime.playback.perf_counter", side_effect=[0, 0.25]):
            receipt = await play_reference(self.session, 1, self.pcm)
        self.assertEqual(receipt["reason"], "underrun")
        self.assertEqual(receipt["played_samples"], 0)
        self.assertFalse(self.session.playback_active)

    async def test_pending_speech_without_held_input_retires_playback(self):
        s = self.session
        task = asyncio.create_task(play_reference(s, 1, self.pcm))
        await asyncio.sleep(0)
        self.assertTrue(s.playback_active)
        await self.gate.accept(1, "", speaker="user", final=False)
        self.assertTrue(s.ex.stop.is_set())
        with self.assertRaises(PermissionError):
            await s.resume()
        await self.gate.accept(1, "嗯", speaker="user", final=True)
        self.assertEqual(s.owner, "paused")
        await s.resume()
        report = await task
        self.assertEqual(report["reason"], "revoked")
        self.assertLess(report["played_samples"], report["requested_samples"])
        self.assertFalse(s.playback_active)
        with self.assertRaises(PermissionError):
            await play_reference(s, 1, self.pcm)

    async def test_own_speech_and_backchannel_allow_the_final_partial_block(self):
        s = self.session
        pcm = self.pcm[: 2 * (QUANTUM + 37)]
        with tempfile.TemporaryDirectory() as tmp:
            tracks = AudioTracks(Path(tmp), self.log, ["agent"])
            task = asyncio.create_task(play_reference(s, 1, pcm, tracks=tracks))
            try:
                await asyncio.sleep(0)
                for i, (speaker, text) in enumerate(
                    (("agent", "停"), ("system", "停"), ("user", "嗯"))
                ):
                    await self.gate.accept(i, text, speaker=speaker, final=True)
                report = await task
            finally:
                tracks.close()
            self.assertEqual(report["reason"], "complete")
            self.assertEqual(report["played_samples"], QUANTUM + 37)
            with wave.open(str(Path(tmp) / "agent.wav"), "rb") as f:
                self.assertEqual(f.readframes(16000), pcm)

    async def test_single_writer_close_and_missing_permission(self):
        s = self.session
        with self.assertRaises(ValueError):
            await play_reference(s, 1, b"x")
        with self.assertRaises(PermissionError):
            await play_reference(
                s, 1, self.pcm, tracks=AudioTracks(Path("."), self.log)
            )
        task = asyncio.create_task(play_reference(s, 1, self.pcm))
        await asyncio.sleep(0)
        with self.assertRaises(PermissionError):
            await play_reference(s, 1, self.pcm)
        await s.close()
        self.assertEqual((await task)["reason"], "revoked")
        with self.assertRaises(PermissionError):
            await play_reference(s, 1, self.pcm)

    async def test_task_cancellation_releases_output_slot(self):
        task = asyncio.create_task(play_reference(self.session, 1, self.pcm))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.session.playback_active)
        self.assertEqual(self.log.emit.call_args.kwargs["reason"], "aborted")
