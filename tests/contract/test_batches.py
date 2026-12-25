import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from recorder.batches import batch_dir


class Batches(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_rotation(self):
        for system, task, value in [
            ("Linux", "quote", "guest"),
            ("Windows", "motion", "drag"),
            ("Windows", "quote", "first"),
            ("Windows", "quote", "second"),
        ]:
            with (
                patch("platform.system", return_value=system),
                batch_dir(self.base, task) as batch,
            ):
                (batch / "data").write_text(value)
        files = list(self.base.glob("runs/*/*/latest/data"))
        self.assertCountEqual(
            [f.read_text() for f in files], ["guest", "drag", "second"]
        )

    def test_failure_and_collect(self):
        with batch_dir(self.base, "quote") as batch:
            (batch / "data").write_text("ok")
        with self.assertRaises(RuntimeError), batch_dir(self.base, "quote"):
            raise RuntimeError("aborted")
        for _ in range(2):
            with batch_dir(self.base, "quote", True) as batch:
                (batch / "data").touch()
        self.assertEqual((batch.parent / "latest/data").read_text(), "ok")
        self.assertEqual(len(list(batch.parent.iterdir())), 3)

    def test_unmanaged_latest(self):
        with (
            self.assertRaises(FileExistsError),
            batch_dir(self.base, "motion") as stage,
        ):
            latest = stage.parents[1] / "latest"
            latest.mkdir()
            (latest / "personal").touch()
        self.assertTrue((latest / "personal").exists())
