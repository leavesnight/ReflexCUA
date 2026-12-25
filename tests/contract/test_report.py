from unittest import TestCase

from benchmarks.report import metrics


class Report(TestCase):
    def test_dispatch_after_replan_and_unconfirmed_stops(self):
        def row(kind, n, **extra):
            return dict(seq=n, timestamp_ms=n * 10, type=kind, **extra)

        rows = [
            row("frame", 1, frame_id=1),
            row("replan", 2, plan_id=2),
            row("dispatch", 3, plan_id=1, frame_id=1, due_ms=29),
            row("ownership", 4, owner="human"),
            row("interrupt", 5, plan_id=3, old_plan_id=2, received_ms=49.0),
            row("dispatch", 6, plan_id=3, frame_id=1, due_ms=59),
        ]
        result = metrics(rows)
        self.assertEqual(result["stale_dispatches"], 1)
        self.assertEqual(result["ownership_violations"], 1)
        self.assertEqual(result["unconfirmed_stops"], 1)
        self.assertIsNone(result["stop_median_ms"])
        rows.append(row("stopped", 7, old_plan_id=2, stopped_ms=68.0))
        result = metrics(rows)
        self.assertEqual(result["stop_p95_ms"], 19)
        self.assertEqual(result["stop_count"], 1)
        self.assertEqual(result["unconfirmed_stops"], 0)
        with self.assertRaises(ValueError):
            metrics(rows + [row("stopped", 8, old_plan_id=2, stopped_ms=75)])
