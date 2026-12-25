from unittest import TestCase

from realtime.clock import Ping, document, estimate
from vmcheck import check, validate_vm


class VM(TestCase):
    def test_drift_offset_and_missing_coverage(self):
        samples = []
        for i in range(12):
            g = (20 + i) * 10**9
            h = g + 3_000_000 + i * 5000
            delay = 15_000_000 if i == 3 else 300_000
            samples.append(Ping(h - delay, g, g + 100, h + 100 + delay))
        mapping = estimate(samples)
        self.assertAlmostEqual(mapping.drift_ppm, 5)
        self.assertEqual(mapping.retained, 11)
        self.assertEqual(mapping.to_host(25 * 10**9), 25 * 10**9 + 3_025_000)
        self.assertIsNone(mapping.to_host(12))
        self.assertIsNone(mapping.to_host(25 * 10**9, limit_ms=0.1))
        self.assertEqual(len(document(samples)["samples"]), 12)
        with self.assertRaises(ValueError):
            estimate(samples[::-1])

    def test_clock_reset(self):
        pings = [
            Ping(i * 10**9 + 1000, i * 10**9, i * 10**9, i * 10**9 + 3000)
            for i in range(8)
        ]
        g = 8 * 10**9
        pings.append(Ping(g + 30_000_000, g, g, g + 31_000_000))
        self.assertIsNone(estimate(pings).to_host(5 * 10**9))

    def test_loopback(self):
        info = 'VMState="running"\nForwarding(0)="SSH,tcp,127.0.0.1,2222,10.0.2.15,22"'
        validate_vm(info, 2222)
        for broken in ("running", "127.0.0.1", "2222"):
            with self.assertRaises(RuntimeError):
                validate_vm(info.replace(broken, ""), 2222)

    def test_no_shell_or_traversal(self):
        for folder in ("../tmp", "x;pwd", "-o", "$HOME"):
            with self.assertRaises(ValueError):
                check("fixture", 2222, folder)
