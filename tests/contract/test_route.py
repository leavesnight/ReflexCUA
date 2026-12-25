import asyncio
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from core.router import Paused, Result, Router
from core.session import decode
from inference.local import parse


class Route(IsolatedAsyncioTestCase):
    def setUp(self):
        self.planners = {i: AsyncMock(return_value=i) for i in (1, 2, 3)}
        self.route = Router(Mock(), self.planners)
        self.inspect = AsyncMock(return_value=1)
        self.commit = AsyncMock(return_value=Result.OK)

    async def test_parallel_and_drop(self):
        event = asyncio.Event()

        async def warm(*args):
            event.set()
            await asyncio.sleep(20)

        self.planners[3] = warm

        async def act(level, tile):
            self.assertTrue(event.is_set())
            return Result.OK

        await self.route.route(1, self.inspect, act, retry_safe=True, speculate=True)
        self.assertFalse(
            any(
                not t.done() and t.get_coro().__name__ == "choose"
                for t in asyncio.all_tasks()
            )
        )

    async def test_verified_recovery_escalation(self):
        self.commit.side_effect = [
            Result.RECOVER,
            Result.MISS,
            Result.OK,
            Result.OK,
            Result.OK,
        ]
        undo = AsyncMock(return_value=True)
        self.assertEqual(
            await self.route.route(
                1,
                self.inspect,
                self.commit,
                retry_safe=True,
                speculate=True,
                recover=undo,
            ),
            3,
        )
        undo.assert_awaited_once()
        self.assertEqual(self.route.start, 3)
        await self.route.route(1, self.inspect, self.commit)
        await self.route.route(1, self.inspect, self.commit)
        self.assertEqual(self.route.start, 1)

    async def test_unknown_not_retried(self):
        self.commit.return_value = Result.UNKNOWN
        with self.assertRaises(Paused):
            await self.route.route(
                1, self.inspect, self.commit, retry_safe=True, speculate=True
            )
        self.commit.assert_awaited_once()

    async def test_recovery_must_match(self):
        self.commit.return_value = Result.RECOVER
        self.inspect.side_effect = [1, 2]
        with self.assertRaises(Paused):
            await self.route.route(
                1,
                self.inspect,
                self.commit,
                retry_safe=True,
                recover=AsyncMock(return_value=True),
            )
        self.commit.assert_awaited_once()

    async def test_stale(self):
        with self.assertRaises(Paused):
            await self.route.route(2, self.inspect, self.commit, speculate=True)
        self.commit.assert_not_awaited()
        self.planners[3].assert_not_awaited()

    def test_model_boundary(self):
        def completion(obj):
            return json.dumps({"choices": [{"message": {"content": json.dumps(obj)}}]})

        self.assertEqual(parse(completion({"tile": 2}), set()), 2)
        for obj in [
            {"tile": True},
            {"tile": -1},
            {"tile": 2, "script": "bad"},
            {"tile": 3},
        ]:
            with self.assertRaises(ValueError):
                parse(completion(obj), {3})

    def test_typed_only(self):
        for action in [
            {"op": "shell", "value": "cmd", "at_ms": 0},
            {"op": "click", "value": "45", "at_ms": 2},
            {"op": "type", "value": "1", "at_ms": 1, "tool": "x"},
        ]:
            with self.assertRaises(ValueError):
                decode({"plan_id": 1, "frame_id": 1, "actions": [action]})
