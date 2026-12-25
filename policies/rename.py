"""An offline example of speculative planning, verified recovery and handback."""

import asyncio

from core.action_chunk import RENAME, Slice
from core.router import Paused, Result, Router
from inference.stream import first_action
from perception.rename import OLD, SIZE, TOOLS, read_scene
from perception.roi import Vision


class Rename:
    def __init__(
        self, session, root, *, pace=0, delay_ms=0, before=None, endpoint=None
    ):
        self.session = session
        self.ex = session.ex
        self.log = self.ex.log
        self.root = root
        self.pace, self.delay_ms = pace, delay_ms
        self.before = before
        self.epoch = session.epoch
        self.attempt = 0
        self.endpoint = endpoint

    def check(self):
        if (
            self.session.owner != "agent"
            or self.session.epoch != self.epoch
            or self.ex.stop.is_set()
        ):
            raise Paused("control lost")

    def scene(self):
        self.check()
        frame = self.ex.frame
        png = (self.root / f"frames/{frame:04}.png").read_bytes()
        return read_scene(Vision(png, frame, self.log))

    async def inspect(self):
        self.check()
        await self.ex.observe()
        return self.scene()

    async def perform(self, op, value, purpose="task"):
        self.check()
        plan, frame = self.ex.plan, self.ex.frame
        if self.before:
            await self.before(purpose, self.session)
        if await self.ex.step(plan, frame, [Slice(0, op, value)], purpose=purpose) != 1:
            raise Paused("action revoked")
        if self.pace:
            await asyncio.sleep(self.pace)
        self.check()

    async def shortcut(self, scene, excluded):
        return 0 if scene.state == "browse" else None

    async def legacy(self, scene, excluded):
        return 1 if scene.legacy else None

    async def fallback(self, scene, excluded):
        if self.endpoint is not None:
            entries = []
            points = {}
            for i, region in enumerate(TOOLS):
                coords = tuple(round(n) for n in region.project(500, 500, SIZE))
                points[coords] = i
                entries.append(
                    {
                        "instruction": f"C {coords[0]} {coords[1]}",
                        "color": "blue" if i in scene.edits else "gray",
                    }
                )
            features = {
                "goal": "Activate the blue rename control. Other controls are gray.",
                "candidates": entries,
            }
            action = await first_action(
                *self.endpoint, features, RENAME, stop=self.ex.stop, timeout=8
            )
            if action is None:
                return None
            if (
                action.op != "click"
                or action.value not in points
                or scene.edits != (points[action.value],)
            ):
                raise ValueError("planner and visual guard disagree")
            return points[action.value] + 2
        # A read-only visual baseline with configurable, explicitly artificial latency.
        await asyncio.sleep(self.delay_ms / 1000)
        return scene.edits[0] + 2 if len(scene.edits) == 1 else None

    async def focus(self, speculate):
        initial = self.scene()
        if initial.state != "browse" or not initial.legacy:
            raise Paused("unexpected initial page")

        async def commit(level, choice):
            self.attempt += 1
            if self.attempt > 1:
                await self.ex.replan("change_level")
            current = self.scene()
            if current != initial:
                raise Paused("scene changed at dispatch")
            self.log.emit(
                "attempt",
                operation_id="focus",
                attempt_id=self.attempt,
                level=level,
                expected="focused",
                frame_id=self.ex.frame,
                plan_id=self.ex.plan,
                goal_epoch=self.epoch,
            )
            if choice == 0:
                await self.perform("hotkey", "F2", "focus")
            else:
                region = OLD if choice == 1 else TOOLS[choice - 2]
                if choice != 1 and choice - 2 not in current.edits:
                    raise Paused("entry changed")
                await self.perform("click", region.project(500, 500, SIZE), "focus")
            after = self.scene()
            if after.state == "focused":
                return Result.OK
            if after == initial:
                return Result.MISS
            if after.state == "panel":
                return Result.RECOVER
            return Result.UNKNOWN

        async def undo():
            await self.ex.replan("undo")
            before = self.ex.frame
            if self.scene().state != "panel":
                return False
            await self.perform("hotkey", "Escape", "rollback")
            ok = self.scene() == initial
            self.log.emit(
                "rollback",
                before_frame_id=before,
                after_frame_id=self.ex.frame,
                verified=ok,
                attempt_id=self.attempt,
                plan_id=self.ex.plan,
            )
            return ok

        router = Router(
            self.log,
            {1: self.shortcut, 2: self.legacy, 3: self.fallback},
            budget_s=10 + self.pace * 8,
            preplan_ttl_s=5 + self.pace * 4,
            stop=self.ex.stop,
        )
        level = await router.route(
            initial,
            self.inspect,
            commit,
            retry_safe=True,
            speculate=speculate,
            recover=undo,
        )
        self.log.emit("handback", from_level=level, to_level=1, operation_id="fill")

    async def fill(self, target):
        await self.ex.replan("focused")
        if self.scene().state != "focused":
            raise Paused("no focus")
        await self.perform("hotkey", "Control+a", "fill")
        if self.scene().state != "focused":
            raise Paused("focus lost")
        await self.perform("type", target, "fill")
        if self.scene().state != "focused":
            raise Paused("input lost focus")

    async def save(self):
        if (await self.inspect()).state != "focused":
            raise Paused("save precondition")
        await self.perform("hotkey", "Enter", "save")
        self.log.emit("save_state", state=self.scene().state, frame_id=self.ex.frame)
