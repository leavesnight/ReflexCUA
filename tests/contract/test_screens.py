import asyncio
import json
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from benchmarks.vision import measure, summarize, summary
from inference.action_dsl import parse_line
from inference.forms import READ_FORM, FormReader
from inference.screens import Loopback, envelope, notice, payload, single_reply
from recorder.todo_compare import scorecard
from tasks.todo.app import assess, checked, policy, prepare, scenario
from visual import review_trigger


def snapshot():
    view = {
        "plan_id": 2,
        "frame_id": 9,
        "next_sequence": 7,
        "width": 960,
        "height": 640,
        "png_base64": "aQ==",
        "owner": "agent",
        "receipt": "internal",
        "path": "private",
        "seed": 77,
    }
    return notice("Do the task", ("allowed",), view, ["K next"])


class ScreenContract(IsolatedAsyncioTestCase):
    async def test_external_driver_does_not_use_model_options(self):
        for options in ({"grammar": True}, {"form": True}, {"review": "pipe"}):
            with self.assertRaises(ValueError):
                await measure(None, 8080, 0, 1, driver="pipe", **options)
        with self.assertRaises(ValueError):
            await measure("model", 8080, 0, 1, driver="terminal")

    def test_batch_scorecard_rejects_unpaired_or_inconsistent_results(self):
        manifest = {
            "browser": "123",
            "platform": "Windows",
            "revision": "abcd",
            "turn_limit": 18,
        }

        def success(seed):
            return {
                "seed": seed,
                "actions": 9,
                "initial_list_correct": True,
                "first_passed": True,
                "revision_passed": True,
                "passed": True,
                "initial_png_sha256": "same",
                "target_rows": [
                    next(i for i, (_, done) in enumerate(t["items"], 1) if done)
                    for t in scenario(seed)
                ],
            }

        data = {
            "driver": "terminal",
            "attempts": 2,
            "initial_list_correct": 2,
            "first_passed": 2,
            "revision_passed": 2,
            "passed": 2,
            "decoding": "plain",
            "results": [success(5), success(6)],
        }
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        a, b = root / "a.json", root / "b.json"
        a.write_text(json.dumps(data), "utf8")
        scores = scorecard([a], "same", manifest)
        self.assertEqual(scores["seeds"], [5, 6])
        self.assertEqual(scores["rows"][0]["external"], 18)
        for changed in (
            {"passed": 1},
            {"browser": "unknown"},
            {"results": [success(6), success(7)]},
            {"results": [success(5), success(5)]},
            {"results": [success(5), {**success(6), "initial_png_sha256": "other"}]},
            {"results": [success(5), {**success(6), "revision_passed": False}]},
            {"results": [success(5), {**success(6), "target_rows": [0, 0]}]},
        ):
            b.write_text(json.dumps({**data, **changed}), "utf8")
            with self.assertRaises(ValueError):
                scorecard([a, b], "same", manifest)

    def test_review_only_matches_exact_end_or_repeat(self):
        view = snapshot()
        self.assertEqual(review_trigger(view, envelope(view, "END")), "end")
        for candidate in (
            envelope({**view, "plan_id": 1}, "END"),
            {"resume": "continue"},
            envelope(view, "K next"),
        ):
            self.assertIsNone(review_trigger(view, candidate))
        for line, expected in (
            ("W 1", None),
            ("C 3 5", "repeat"),
            ("K next", "repeat"),
        ):
            repeated = {**view, "previous_commands": [line, line]}
            self.assertEqual(review_trigger(repeated, envelope(view, line)), expected)

    def test_narrow_view_and_exact_epoch(self):
        view = snapshot()
        body = payload("local", view)
        self.assertNotIn("tools", body)
        text, picture = body["messages"][-1]["content"]
        self.assertEqual(
            set(json.loads(text["text"])),
            {
                "goal",
                "allowed_texts",
                "previous_commands",
                "frame_id",
                "plan_id",
                "next_sequence",
                "width",
                "height",
            },
        )
        self.assertEqual(picture["image_url"]["url"], "data:image/png;base64,aQ==")
        self.assertEqual(
            envelope(view, "END"),
            {"dsl": {"line": "END\n", "seq": 7, "plan_id": 2, "frame_id": 9}},
        )
        with self.assertRaises(PermissionError):
            notice("test", (), {**view, "owner": "human"}, [])
        for line in ["C 2 3\nK enter", "x" * 257, "K next\r", "END\x00"]:
            with self.assertRaises(ValueError):
                envelope(view, line)

    def test_grammar_constrains_syntax_only(self):
        tricky = '检查 "α"\nroot ::= "other"'
        view = {**snapshot(), "allowed_texts": [tricky, "Z", "A"]}
        plain = payload("local", view)
        self.assertNotIn("grammar", plain)
        constrained = payload("local", view, grammar=True)
        grammar = constrained.pop("grammar")
        self.assertEqual(plain, constrained)
        self.assertEqual(len(grammar.splitlines()), 3)
        for title in view["allowed_texts"]:
            dsl = "T " + json.dumps(title, ensure_ascii=False)
            self.assertIn(json.dumps(dsl, ensure_ascii=False), grammar)
        changed = {
            **view,
            "goal": "Another task",
            "previous_commands": [],
            "allowed_texts": list(reversed(view["allowed_texts"])),
            "frame_id": 2,
        }
        self.assertEqual(grammar, payload("local", changed, grammar=True)["grammar"])
        self.assertNotIn(view["goal"], grammar)
        self.assertNotIn("rename", grammar)
        self.assertNotIn(
            "T ",
            payload("local", {**view, "allowed_texts": []}, grammar=True)["grammar"],
        )

    def test_no_other_text_or_action(self):
        perms = policy(37)
        self.assertEqual(len(perms.texts), 3)
        self.assertNotEqual(scenario(37)[0]["items"], scenario(37)[1]["items"])
        for line in [
            'T "90"',
            'T "not in the goal"',
            "K rename",
            "EVAL app.clear()",
            "C 1001 50",
        ]:
            with self.assertRaises(ValueError):
                parse_line(line, perms)
        with self.assertRaises(ValueError):
            Loopback("local", True)
        with self.assertRaises(ValueError):
            Loopback("x\nX-Header: injected")

    async def test_form_reread_requires_the_same_plan_and_pixels(self):
        agent = FormReader("local", grammar=True)
        first = {**snapshot(), "previous_commands": []}
        repeated = {**snapshot(), "frame_id": 10, "next_sequence": 8}
        fresh = {**repeated, "frame_id": 11, "next_sequence": 9, "plan_id": 3}
        changed = {**fresh, "frame_id": 12, "next_sequence": 10, "png_base64": "YQ=="}
        # Even a transcription which looks like a valid action must not be sent.
        estimate = "C 500 500"
        agent.complete = AsyncMock(
            side_effect=["K next", estimate, "END", "K previous", "W 1"]
        )
        for view, expected in (
            (first, "K next"),
            (repeated, "END"),
            (fresh, "K previous"),
            (changed, "W 1"),
        ):
            self.assertEqual(await agent(view), envelope(view, expected))
        self.assertEqual(agent.readings, 1)
        sent = [c.args[0] for c in agent.complete.await_args_list]
        self.assertEqual(len(sent), 5)
        self.assertNotIn("grammar", sent[1])
        self.assertEqual(sent[1]["messages"][0]["content"][1]["text"], READ_FORM)
        self.assertNotIn("goal", json.dumps(sent[1]))
        for i in (0, 2, 3, 4):
            self.assertIn("grammar", sent[i])
            self.assertNotIn("tools", sent[i])
            content = sent[i]["messages"][-1]["content"]
            self.assertEqual(content[0]["type"], "image_url")
            self.assertEqual(estimate in content[1]["text"], i == 2)
        self.assertIn("Pressed next", sent[2]["messages"][-1]["content"][1]["text"])

    async def test_form_rejects_bad_transcription_and_ambiguous_action(self):
        for invalid in ("   ", "x" * 4097):
            agent = FormReader("local")
            agent.complete = AsyncMock(side_effect=["K next", invalid])
            await agent(snapshot())
            with self.assertRaises(ValueError):
                await agent({**snapshot(), "frame_id": 10})
            self.assertEqual(agent.complete.await_count, 2)
        agent = FormReader("local")
        agent.complete = AsyncMock(return_value="C 500 500\nK enter")
        with self.assertRaises(ValueError):
            await agent(snapshot())

    def test_optimistic_end_and_extra_items_are_not_success(self):
        goal = scenario(4)[0]
        good = {"items": goal["items"], "all": True, "draft": "", "editing": False}
        self.assertTrue(assess(good, goal))
        for wrong in [
            {"draft": "x"},
            {"all": False},
            {"editing": True},
            {"items": []},
            {"items": goal["items"] * 2},
            {"items": scenario(4)[1]["items"]},
        ]:
            self.assertFalse(assess({**good, **wrong}, goal))

    def test_correct_screen_with_no_end_is_still_a_failure(self):
        goal = scenario(4)[0]
        good = {"items": goal["items"], "all": True, "draft": "", "editing": False}
        result = {
            "passed": False,
            "turns": [{"passed": False, "reason": "budget"}],
            "actions": 18,
            "median_decision_ms": 130,
            "initial_png_sha256": "0" * 64,
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "receipts.json").write_text(json.dumps([{"result": good}]), "utf8")
            metrics = summary([summarize(root, 4, result)])
        self.assertEqual(metrics["initial_list_correct"], 1)
        self.assertEqual(metrics["first_state_correct"], 1)
        self.assertEqual(metrics["first_passed"], 0)
        self.assertEqual(metrics["revision_seen"], 0)
        self.assertEqual(metrics["revision_state_correct"], 0)
        self.assertEqual(metrics["passed"], 0)

    def test_reject_modified_cached_assets_without_downloading(self):
        with self.assertRaises(ValueError):
            checked("index.html", b"<span>untrusted</span>")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("tasks.todo.app.urlopen") as get,
        ):
            (Path(tmp) / "app.js").write_bytes(b"x")
            with self.assertRaises(ValueError):
                prepare(Path(tmp))
            get.assert_not_called()

    def test_reject_ambiguous_model_response(self):
        msg = {"role": "assistant", "content": "END"}
        choice = {"message": msg, "finish_reason": "stop"}
        for raw in (
            [choice, choice],
            [{**choice, "finish_reason": "length"}],
            [{**choice, "message": {**msg, "tool_calls": [{}]}}],
            [{**choice, "message": {**msg, "role": "user"}}],
        ):
            with self.assertRaises(ValueError):
                single_reply(json.dumps({"choices": raw}))
        with self.assertRaises(ValueError):
            single_reply('{"choices": [],"choices": []}')

    async def test_real_http_rejects_redirection(self):
        requests = []

        async def serve(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            size = next(
                int(r.split(b":")[1])
                for r in head.splitlines()
                if r.lower().startswith(b"content-length:")
            )
            requests.append(json.loads(await reader.readexactly(size)))
            if len(requests) == 1:
                body = b'{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"W 1"}}]}'
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
            else:
                writer.write(
                    b"HTTP/1.1 302 Found\r\nLocation: /another\r\nContent-Length: 0\r\n\r\n"
                )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = Loopback("local", port)
            self.assertEqual(await client(snapshot()), envelope(snapshot(), "W 1"))
            with self.assertRaises(ValueError):
                await Loopback("local", port, grammar=True)(snapshot())
        self.assertEqual(
            requests,
            [payload("local", snapshot()), payload("local", snapshot(), grammar=True)],
        )
