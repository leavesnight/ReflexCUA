import asyncio
from dataclasses import asdict

from core.action_chunk import Slice, validate


class Executor:
    def __init__(self, adapter, trace):
        self.adapter, self.log = adapter, trace
        self.plan = 1
        self.frame = 0
        self.held = set()
        self.stop = asyncio.Event()
        self.lock = asyncio.Lock()
        self.chunk = 0
        self.frame_plan = None

    async def observe(self):
        async with self.lock:
            return await self._capture()

    async def _capture(self):
        plan = self.plan
        self.frame += 1
        self.frame_plan = None
        path = f"frames/{self.frame:04}.png"
        await self.adapter.capture(path)
        self.frame_plan = plan
        self.log.emit("frame", frame_id=self.frame, path=path, plan_id=plan)
        return self.frame

    async def release(self):
        for button in sorted(self.held):
            await self.adapter.send("up", button)
            self.held.remove(button)
            self.log.emit("cleanup", button=button, plan_id=self.plan)

    async def interrupt(self, text, source="script_text"):
        old = self.plan
        self.stop.set()
        self.plan += 1
        self.log.emit(
            "interrupt",
            source=source,
            text=text,
            old_plan_id=old,
            plan_id=self.plan,
        )
        async with self.lock:
            await self.release()
            self.log.emit("stopped", plan_id=self.plan, old_plan_id=old)

    async def resume(self):
        async with self.lock:
            plan = self.plan
            await self.release()
            frame = await self._capture()
            if plan != self.plan:
                raise RuntimeError("interrupted while resuming")
            self.stop = asyncio.Event()
            self.log.emit("resume", plan_id=self.plan)
            return frame

    async def step(self, plan_id, frame_id, actions, late_ms=50):
        actions = tuple(
            Slice(
                s.at_ms, s.op, tuple(s.value) if isinstance(s.value, list) else s.value
            )
            for s in actions
        )
        validate(actions)
        async with self.lock:
            if (
                self.stop.is_set()
                or plan_id != self.plan
                or frame_id != self.frame
                or self.frame_plan != self.plan
                or not frame_id
            ):
                self.log.emit("rejected", plan_id=plan_id, frame_id=frame_id)
                return 0
            held = self.held.copy()
            for s in actions:
                if s.op in ("down", "up"):
                    if (s.value in held) != (s.op == "up"):
                        raise ValueError("unpaired mouse button")
                    if s.op == "down":
                        held.add(s.value)
                    else:
                        held.remove(s.value)
            self.chunk += 1
            ids = {"plan_id": plan_id, "frame_id": frame_id, "chunk_id": self.chunk}
            self.log.emit("prediction", slices=[asdict(s) for s in actions], **ids)
            start = self.log.now()
            count = 0
            reason = "complete"
            try:
                for i, s in enumerate(actions):
                    due = start + s.at_ms
                    delay = (due - self.log.now()) / 1000
                    if delay > 0:
                        try:
                            await asyncio.wait_for(self.stop.wait(), delay)
                        except TimeoutError:
                            pass
                    if self.stop.is_set():
                        reason = "interrupt"
                        break
                    if self.plan != plan_id or self.frame != frame_id:
                        self.stop.set()
                        reason = "stale"
                        break
                    if self.log.now() - due > late_ms:
                        reason = "late"
                        self.stop.set()
                        break
                    if s.op in ("down", "up"):
                        if (s.value in self.held) != (s.op == "up"):
                            raise ValueError("unpaired mouse button")
                        self.held.add(s.value)
                    self.log.emit(
                        "dispatch",
                        source="agent",
                        slice_id=i,
                        due_ms=due,
                        op=s.op,
                        value=s.value,
                        **ids,
                    )
                    await self.adapter.send(s.op, s.value)
                    if s.op == "up":
                        self.held.remove(s.value)
                    count += 1
                    self.log.emit("ack", source="agent", slice_id=i, **ids)
                if self.stop.is_set() and reason == "complete":
                    reason = "interrupt"
            except BaseException:
                self.stop.set()
                reason = "unknown"
                raise
            finally:
                if self.stop.is_set():
                    await self.release()
                self.log.emit(
                    "chunk_end",
                    executed_count=count,
                    stop_reason=reason,
                    held_after=sorted(self.held),
                    **ids,
                )
            if not self.stop.is_set():
                try:
                    await self._capture()
                except BaseException:
                    self.stop.set()
                    await self.release()
                    raise
            return count
