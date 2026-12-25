import asyncio
import json
from unittest import IsolatedAsyncioTestCase

from inference.local import local_planner
from perception.beacon import Scene


class Loopback(IsolatedAsyncioTestCase):
    async def test_requests_and_response(self):
        received = []

        async def serve(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            size = next(
                int(r.split(b":")[1])
                for r in head.splitlines()
                if r.lower().startswith(b"content-length:")
            )
            received.append(
                (head.splitlines()[0], json.loads(await reader.readexactly(size)))
            )
            data = json.dumps(
                {"choices": [{"message": {"content": '{"tile": 5}'}}]}
            ).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(data)).encode()
                + b"\r\n\r\n"
                + data
            )
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            model = local_planner("local-test", server.sockets[0].getsockname()[1])
            result = await model(
                Scene(0, ((0, 0, 0),) * 8, tuple(i == 5 for i in range(8))), {2}
            )
        self.assertEqual(result, 5)
        head, payload = received[0]
        self.assertEqual(head, b"POST /v1/chat/completions HTTP/1.1")
        self.assertEqual(payload["model"], "local-test")
        self.assertNotIn("tools", payload)
        self.assertEqual(
            json.loads(payload["messages"][-1]["content"])["excluded"], [2]
        )
