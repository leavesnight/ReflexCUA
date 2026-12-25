import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless

from adapters.audited_linux import parse_trace
from recorder.dataset import build, publish_audited, verify_archive
from strict_quote import collect


class Audit(TestCase):
    def test_reject_foreign_or_incomplete_trace(self):
        trace = (
            "prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) = 0\n"
            "prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, {len=18}) = 0\n"
            'read(0, "abcd", 4) = 4\n'
            'write(1, "T", 1) = 1\n'
            "exit_group(0) = ?\n"
            "+++ exited with 0 +++\n"
        )
        self.assertEqual(parse_trace(trace, 4, 1)["network"], 0)
        for bad in [
            trace.replace("NO_NEW_PRIVS", "UNKNOWN"),
            trace.replace("read(0,", "read(4,"),
            trace.replace(" = 4", " = 2"),
            trace.replace("write(1", "write(2"),
            trace.replace("write(1", "socket(1,1,0) = -1\nwrite(1"),
            trace.replace("write(1", 'access("file", 0) = -1\nwrite(1'),
            trace.replace("write(1", "clone() = -1\nwrite(1"),
            trace.replace("with 0", "with 1"),
            trace + trace,
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_trace(bad, 4, 1)


@skipUnless(
    sys.platform == "linux" and os.getenv("REFLEX_AUDIT_TEST") == "1",
    "requires Linux x86-64, gcc, static libc, bwrap, strace and offline Chromium",
)
class IsolatedQuote(IsolatedAsyncioTestCase):
    async def test_verified_policy(self):
        with TemporaryDirectory() as tmp:
            batch = Path(tmp)
            result = await collect(batch, 1)
            self.assertEqual(result["blocked"], ["execve", "access", "socket"])
            self.assertEqual(result["samples"], 13)
            path = batch / "labels.zip"
            self.assertEqual(
                verify_archive(
                    path, audit_pin=result["audit_pin"], require_gui_only=True
                )["episodes"],
                2,
            )
            with self.assertRaisesRegex(ValueError, "pin"):
                verify_archive(path)
            with self.assertRaisesRegex(ValueError, "pin"):
                verify_archive(path, audit_pin="0" * 64)
            with self.assertRaisesRegex(ValueError, "mix"):
                build([batch], batch / "mixed.zip")
            root = batch / "000-change"
            log = root / "events.jsonl"
            events = [json.loads(line) for line in log.read_text("utf8").splitlines()]
            for field in (
                "policy_hash",
                "frame_id",
                "network",
                "input_sha256",
                "command",
            ):
                rows = deepcopy(events)
                item = next(row for row in rows if row["type"] == "policy_audit")
                if field == "network":
                    item["proof"]["audit"][field] = 1
                elif field in ("command", "input_sha256"):
                    item["proof"][field] = "incorrect"
                else:
                    item[field] = 0
                log.write_text(
                    "".join(json.dumps(row) + "\n" for row in rows), encoding="utf8"
                )
                with self.subTest(field=field), self.assertRaises(ValueError):
                    publish_audited([root], batch / "bad.zip")
                self.assertFalse((batch / "bad.zip").exists())
