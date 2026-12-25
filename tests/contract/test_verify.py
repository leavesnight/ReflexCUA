import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from verify import configure, parse, summary


class Acceptance(TestCase):
    def test_missing_or_skipped_integration_fails_run(self):
        result = Mock(
            testsRun=1,
            passed=["test_rename.RenameGUI.test_cases"],
            skipped=[],
            failures=[],
            errors=[],
        )
        result.wasSuccessful.return_value = True
        self.assertFalse(summary(result, {"test_beacon"}, 2)["ok"])
        self.assertTrue(summary(result, {"test_rename"}, 2)["ok"])
        other = Mock()
        other.id.return_value = "test_rename.Group.test_more"
        result.skipped = [(other, "not available")]
        self.assertFalse(summary(result, {"test_rename"}, 2)["ok"])
        self.assertTrue(summary(result, set(), 2)["ok"])

    def test_integrations_are_opt_in(self):
        with patch.dict(os.environ, {"REFLEX_NATIVE_TEST": "1"}):
            self.assertEqual(configure(parse([])), ({}, set()))
            flags, groups = configure(parse(["--browser"]))
            self.assertEqual(flags, {"REFLEX_BROWSER_TEST": "1"})
            self.assertIn("test_barge_in", groups)
            self.assertNotIn("test_beacon", groups)

    def test_missing_model_and_existing_report(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                configure(parse(["--asr", tmp]))
            report = Path(tmp) / "test.json"
            report.write_text("keep", encoding="utf8")
            with self.assertRaises(ValueError):
                configure(parse(["--report", str(report)]))
            self.assertEqual(report.read_text("utf8"), "keep")
