import os
import unittest
from pathlib import Path

from benchmarks.barge_in import measure


@unittest.skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "opt-in offline Chromium")
class BargeIn(unittest.IsolatedAsyncioTestCase):
    async def test_actions_and_application_events(self):
        model = Path(os.environ["REFLEX_ASR"]) if os.getenv("REFLEX_ASR") else None
        result = await measure(1, model)
        self.assertEqual(result["passed"], 8 + int(bool(model)))
        self.assertEqual(result["stops"], 5 + int(bool(model)))
        self.assertEqual(result["continued"], 3)
        self.assertEqual(result["stale_dispatches"], 0)
        for trial in result["trials"]:
            self.assertEqual(trial["target_events"], 7 if trial["stopped"] else 8)
            if trial["case"] == "wav":
                self.assertGreaterEqual(trial["activity_to_stop_ms"], 0)
                duplex = trial["duplex"]
                self.assertEqual(duplex["output"], "digital")
                self.assertGreater(duplex["played_samples"], 0)
                self.assertGreater(duplex["discarded_samples"], 0)
                self.assertGreater(duplex["user_samples"], 0)
                self.assertGreater(duplex["active_overlap_ms"], 0)
                self.assertGreaterEqual(duplex["activity_to_output_close_ms"], 0)
            if trial["case"] == "takeover":
                self.assertEqual(trial["owner"], "human")
