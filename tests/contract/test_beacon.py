import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless

from beacon import run


@skipUnless(
    os.getenv("REFLEX_NATIVE_TEST") == "1",
    "set REFLEX_NATIVE_TEST=1 for real isolated native benchmark",
)
class Native(IsolatedAsyncioTestCase):
    async def test_gui_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = await run(root, 42)
            self.assertTrue(result["passed"])
            self.assertEqual(result["levels"], [1, 2, 3, 3, 2, 1])
            self.assertEqual(result["attempts"], 8)
            self.assertEqual(result["metrics"]["stale_dispatches"], 0)
            self.assertTrue((root / "screen.mp4").stat().st_size)
