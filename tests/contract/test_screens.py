import asyncio
import json
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from inference.action_dsl import parse_line
from inference.screens import Loopback, envelope, notice, payload, single_reply
from tasks.todo.app import assess, checked, policy, prepare, scenario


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
            client = Loopback("local", server.sockets[0].getsockname()[1])
            self.assertEqual(await client(snapshot()), envelope(snapshot(), "W 1"))
            with self.assertRaises(ValueError):
                await client(snapshot())
        self.assertEqual(requests, [payload("local", snapshot())] * 2)
