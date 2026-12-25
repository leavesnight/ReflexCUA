import copy
import hashlib
import json
import os
import tempfile
import wave
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless

from inference.screens import annotated_line
from realtime.dialogue import SCRIPTS, injection_time
from recorder.duplex_media import activity, align, projection, write_json
from recorder.evidence import load
from recorder.grading import annotate, group, template
from recorder.trajectory import action, gesture, publish, verify


def sample():
    return {
        "trajectory_id": "sample",
        "goal": "Export once",
        "goal_updates": [],
        "capture": {
            "task": "quote",
            "case": "change",
            "platform": "Windows",
            "profile": "duplex/1",
            "evidence_sha256": "digest",
            "annotation_source": None,
        },
        "verifier": {
            "passed": True,
            "tier": None,
            "rechecked": True,
            "failure_tags": [],
        },
        "steps": [{"step_idx": 1, "reasoning": None, "step_confidence": None}],
    }


class Timelines(TestCase):
    def test_interrupt_releases_drag_without_minting_an_agent_up(self):
        origin = {"type": "move_to", "x": 200, "y": 450, "pixel_xy": [192, 288]}
        events = [
            {"type": "down", "value": "left", "offset_ms": 0},
            {**origin, "x": 420, "pixel_xy": [403, 288], "offset_ms": 67},
        ]
        self.assertEqual(gesture(events, origin, None)["type"], "action_chunk")
        result = gesture(events, origin, {"button": "left", "offset_ms": 81.7})
        self.assertEqual(
            (result["type"], result["ms"], result["release"]), ("drag", 81.7, "system")
        )
        self.assertEqual(result["end_pixel_xy"], [403, 288])
        self.assertEqual(result["events"][-1]["type"], "move_to")
        self.assertEqual(
            gesture(
                [origin, *events, {"type": "up", "value": "left", "offset_ms": 120}],
                None,
                None,
            )["release"],
            "agent",
        )

    def test_audio_island_placement_and_overlap(self):
        on = b"\x00\x10" * 160
        quiet = bytes(320)
        packed = 2 * on
        parts = [
            {
                "offset_samples": 0,
                "samples": 160,
                "start_ms": 37,
                "end_ms": 47,
                "active": True,
            },
            {
                "offset_samples": 160,
                "samples": 160,
                "start_ms": 57,
                "end_ms": 67,
                "active": True,
            },
        ]
        user = align(packed, parts, 27, 640)
        self.assertEqual(user, quiet + on + quiet + on)
        states = activity({"user": user, "agent": quiet * 2 + on * 2})
        self.assertEqual(
            [s["state"] for s in states], ["quiet", "user", "agent", "both"]
        )
        self.assertEqual(states[-1]["end_ms"], 40)
        for change in (
            {"offset_samples": 1},
            {"active": False},
            {"samples": 159},
            {"start_ms": 46, "end_ms": 56},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                align(packed, [parts[0], {**parts[1], **change}], 27, 640)
        with self.assertRaises(ValueError):
            injection_time(quiet * 130)

    def test_each_frame_is_causal(self):
        stamps = [0, 11, 166.7, 501, 550]
        schedule = list(projection(stamps, 834))
        self.assertEqual(schedule, [0, 1, 2, 2, 4, 4])
        for tick, idx in enumerate(schedule):
            self.assertLessEqual(stamps[idx], tick * 1000 / 6)
        for invalid in ([1, 5], [0, 1, 1], [0, 2, 1], [0, 1000]):
            with self.assertRaises(ValueError):
                list(projection(invalid, 600))

    def test_physical_coordinates_are_preserved(self):
        e = {"op": "click", "value": [500, 601], "pixel_xy": [960, 648]}
        self.assertEqual(
            action(e, [1920, 1080]),
            {"type": "left_click", "x": 500, "y": 600, "pixel_xy": [960, 648]},
        )
        with self.assertRaises(ValueError):
            action({**e, "pixel_xy": [959, 648]}, [1920, 1080])
        self.assertEqual(
            action({"op": "hotkey", "value": "Control+a"}, [960, 640])["keys"],
            ["ctrl", "a"],
        )
        self.assertFalse(action({"op": "type", "value": "你好"}, [960, 640])["enter"])
        with self.assertRaises(ValueError):
            action({"op": "bash", "value": "unavailable"}, [960, 640])

    def test_labels_are_bound_and_outside_the_command(self):
        valid = {"command": "K enter", "label": "Add current entry", "confidence": 0.93}
        cmd, label = annotated_line(json.dumps(valid))
        self.assertEqual(cmd, "K enter")
        self.assertEqual(label["confidence"], 0.93)
        for changes in (
            {"confidence": True},
            {"confidence": float("nan")},
            {"confidence": 1.2},
            {"label": "first\nsecond"},
            {"script": "K next"},
        ):
            with self.assertRaises(ValueError):
                annotated_line(json.dumps({**valid, **changes}))

    def test_grading_does_not_treat_a_user_revision_as_agent_recovery(self):
        item = sample()
        review = template(item)
        review.update(consistent=True, loop_free=True, recovered=False)
        review["steps"][0].update(reasoning="Focus the price box", step_confidence=0.94)
        annotate(item, review)
        self.assertEqual(item["verifier"]["tier"], "A")
        for bad in (
            {"trajectory_id": "another"},
            {"evidence_sha256": "stale"},
            {"steps": []},
            {"loop_free": 1},
        ):
            with self.assertRaises(ValueError):
                annotate(sample(), {**review, **bad})
        item = sample()
        review["steps"][0]["step_confidence"] = 0.76
        annotate(item, review)
        self.assertIsNone(item["verifier"]["tier"])
        item = sample()
        annotate(item, {**review, "recovered": True, "failure_tags": ["grounding"]})
        self.assertEqual(item["verifier"]["tier"], "B")
        item = sample()
        item["steps"][0].update(reasoning="Live", step_confidence=0.97)
        with self.assertRaises(ValueError):
            annotate(item, review)

    def test_failure_groups_need_distinct_attempts_on_same_goal(self):
        items = [sample() for _ in range(8)]
        with self.assertRaises(ValueError):
            group(items)
        for i, item in enumerate(items):
            item["trajectory_id"] = str(i)
            item["capture"]["evidence_sha256"] = str(i)
            item["verifier"]["passed"] = i < 4
        self.assertEqual(group(items)["group_tier"], "C")
        other = copy.deepcopy(items)
        other[-1]["goal"] = "another"
        with self.assertRaises(ValueError):
            group(other)
        for item in items:
            item["verifier"]["passed"] = False
        self.assertIsNone(group(items)["group_tier"])
        for item in items:
            item["verifier"]["failure_tags"] = ["environment"]
        self.assertEqual(group(items)["group_tier"], "D")


@skipUnless(os.getenv("REFLEX_BROWSER_TEST") == "1", "offline Chromium")
class DuplexScreen(IsolatedAsyncioTestCase):
    async def test_collect_publishes_silent_timed_trajectory_and_preserves_failed_verdict(
        self,
    ):
        from playwright.async_api import async_playwright

        from demo import run
        from recorder.batches import batch_dir, collecting

        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with batch_dir(base, "quote", collect=True) as batch:
            self.assertTrue(collecting(batch))
            self.assertFalse(collecting(base))
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    executable_path=os.getenv("REFLEX_CHROME")
                )
                try:
                    await run(browser, "wrong", batch)
                finally:
                    await browser.close()
        self.assertFalse(collecting(batch))
        root = next(batch.glob("wrong-*"))
        item = verify(root)
        self.assertFalse(item["verifier"]["passed"])
        self.assertEqual(item["capture"]["profile"], "screen/1")
        self.assertEqual(item["full_duplex_events"], [])
        self.assertEqual(len(item["goal_updates"]), 1)
        self.assertIn("no_duplex_audio", item["capture"]["issues"])
        self.assertFalse((root / "user.wav").exists())
        self.assertFalse((root / "agent.wav").exists())

    async def test_record_cancel_verify_and_reject_tampering(self):
        # Constant PCM and fake recognition for timing/validation only.
        from duplex import capture

        class Stub:
            def read(self, block, *, final=False):
                return SCRIPTS["quote"]["interrupt"] if final else ""

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "speech"
        folder.mkdir()
        hashes = {}
        for role in SCRIPTS["quote"]:
            p = folder / f"quote-{role}.wav"
            with wave.open(str(p), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", ""))
                stream.writeframes(b"\x00\x10" * (18000 if role == "pending" else 3840))
            hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
        write_json(folder / "fixtures.json", {"text": SCRIPTS, "sha256": hashes})
        episode = root / "quote"
        await capture(episode, "quote", engine=Stub(), fixtures=folder)
        item = publish(episode)
        self.assertEqual(verify(episode), item)
        self.assertIsNone(item["verifier"]["tier"])
        self.assertEqual(item["cancelled_chunks"][0]["mask"], [0])
        self.assertEqual(len(item["steps"]), 8)
        self.assertEqual(
            [r["plan_id"] for r in item["full_duplex_events"]], [1, 1, 1, 2, 2]
        )
        self.assertIsNone(item["full_duplex_events"][2]["content"])
        self.assertNotIn("八十五", item["goal"])
        for s in item["steps"]:
            self.assertLessEqual(s["obs_ms"], s["timestamp_ms"])
            self.assertLess(s["timestamp_ms"], s["post_ms"])
        for name, change in [
            (
                "trajectory.json",
                lambda v: v["steps"][0].update(
                    obs_screenshot=v["steps"][2]["post_screenshot"]
                ),
            ),
            ("timeline.json", lambda v: v["video_frame_sources"].__setitem__(0, 1)),
            ("audio.json", lambda v: v["segments"]["user"][0].update(active=False)),
        ]:
            path = episode / name
            saved = path.read_bytes()
            obj = load(episode, name)
            change(obj)
            path.write_text(json.dumps(obj), "utf8")
            with self.assertRaises(ValueError):
                verify(episode)
            path.write_bytes(saved)
        for name in ("artifacts/quote.csv", "audio/user.wav"):
            path = episode / name
            saved = path.read_bytes()
            path.write_bytes(saved[:-2] + b"\x01\x02")
            with self.assertRaises(ValueError):
                verify(episode)
            path.write_bytes(saved)
