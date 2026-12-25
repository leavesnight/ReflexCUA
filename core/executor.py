import asyncio
import math
from dataclasses import asdict
from time import perf_counter

from adapters.base import DesktopAdapter, ImmediateInput, point
from core.action_chunk import QUOTE, Slice, validate


def _transition(held, action):
    if action.op not in ("down", "up", "keydown", "keyup"):
        if held and action.op in ("click", "hotkey", "type"):
            raise ValueError("release held inputs first")
        return None
    key = ("key:" if action.op.startswith("key") else "") + action.value
    down = action.op.endswith("down")
    if (key in held) == down:
        raise ValueError("unpaired input")
    if down:
        held.add(key)
    return None if down else key


class Executor:
    def __init__(
        self,
        adapter: DesktopAdapter,
        trace,
        *,
        policy=QUOTE,
        send_timeout=1.0,
        capture_timeout=3.0,
    ):
        if any(
            type(t) not in (int, float) or not math.isfinite(t) or t <= 0
            for t in (send_timeout, capture_timeout)
        ):
            raise ValueError("positive finite adapter deadlines required")
        self.send_timeout = send_timeout
        self.capture_timeout = capture_timeout
        self.faulted = None
        self.adapter, self.log = adapter, trace
        self.policy = policy
        self.plan = 1
        self.frame = 0
        self.held = set()
        self.pending_speech = set()
        self.in_flight = False
        self.stop = asyncio.Event()
        self.lock = asyncio.Lock()
        self.chunk = 0
        self.frame_plan = None
        self.frame_ms = None

    async def _io(self, kind, method, *args):
        timeout = self.capture_timeout if kind == "capture" else self.send_timeout
        try:
            if kind in ("send", "release") and isinstance(self.adapter, ImmediateInput):
                # An asyncio timer cannot pre-empt a synchronous platform call.
                # Check elapsed time before dispatching another slice instead.
                deadline = perf_counter() + timeout
                self.adapter.send_now(*args)
                if perf_counter() > deadline:
                    raise TimeoutError("synchronous input deadline exceeded")
                return
            async with asyncio.timeout(timeout):
                return await method(*args)
        except BaseException as exc:
            self.faulted = self.faulted or kind
            self.stop.set()
            self.log.emit(
                "adapter_fault",
                operation=kind,
                error=type(exc).__name__,
                plan_id=self.plan,
            )
            raise

    async def observe(self):
        async with self.lock:
            try:
                return await self._capture()
            except BaseException:
                self.stop.set()
                await self.release()
                raise

    async def _capture(self):
        plan = self.plan
        self.frame += 1
        self.frame_plan = None
        path = f"frames/{self.frame:04}.png"
        self.frame_ms = self.log.now()
        await self._io("capture", self.adapter.capture, path)
        self.frame_plan = plan
        self.log.emit(
            "frame",
            frame_id=self.frame,
            path=path,
            plan_id=plan,
            capture_ms=self.frame_ms,
        )
        return self.frame

    async def release(self):
        errors = []
        for button in sorted(self.held):
            op = "keyup" if button.startswith("key:") else "up"
            try:
                await self._io(
                    "release", self.adapter.send, op, button.removeprefix("key:")
                )
                self.held.remove(button)
                self.log.emit("cleanup", button=button, plan_id=self.plan)
            except Exception as exc:  # noqa: BLE001 - try every held input before failing
                errors.append(exc)
        if errors:
            self.stop.set()
            raise ExceptionGroup("input release incomplete", errors)

    async def interrupt(self, text, source="script_text"):
        received = self.log.now()
        old = self.plan
        self.stop.set()
        self.plan += 1
        version = self.plan
        try:
            self.log.emit(
                "interrupt",
                source=source,
                text=text,
                old_plan_id=old,
                plan_id=version,
                received_ms=received,
            )
        finally:
            async with self.lock:
                await self.release()
        info = {
            "plan_id": version,
            "received_ms": received,
            "stopped_ms": self.log.now(),
        }
        self.log.emit("stopped", old_plan_id=old, **info)
        return info

    async def replan(self, reason):
        """Retire action IDs at a verified boundary without changing the user's goal."""
        async with self.lock:
            if self.stop.is_set() or self.held:
                raise RuntimeError("cannot replan")
            self.plan += 1
            try:
                self.log.emit("replan", plan_id=self.plan, reason=reason)
                return await self._capture()
            except BaseException:
                self.stop.set()
                raise

    async def resume(self):
        plan = self.plan
        async with self.lock:
            if self.faulted:
                raise RuntimeError("unconfirmed device state, reset required")
            if not self.stop.is_set() or plan != self.plan or self.pending_speech:
                raise RuntimeError("resume authorization expired")
            await self.release()
            frame = await self._capture()
            if plan != self.plan or self.pending_speech:
                raise RuntimeError("interrupted while resuming")
            self.log.emit("resume", plan_id=self.plan)
            self.stop = asyncio.Event()
            return frame

    async def step(
        self, plan_id, frame_id, actions, late_ms=50, *, purpose="task", receipt=None
    ):
        actions = tuple(
            Slice(
                s.at_ms, s.op, tuple(s.value) if isinstance(s.value, list) else s.value
            )
            for s in actions
        )
        validate(actions, self.policy)
        async with self.lock:
            if (
                self.stop.is_set()
                or plan_id != self.plan
                or frame_id != self.frame
                or self.frame_plan != self.plan
                or not frame_id
            ):
                self.log.emit("rejected", plan_id=plan_id, frame_id=frame_id)
                if receipt is not None:
                    receipt.update(
                        chunk_id=None,
                        cancelled_from=0,
                        held_after=sorted(self.held),
                        stop_reason="rejected",
                    )
                return 0
            held = self.held.copy()
            for s in actions:
                if (release := _transition(held, s)) is not None:
                    held.remove(release)
            self.chunk += 1
            ids = {"plan_id": plan_id, "frame_id": frame_id, "chunk_id": self.chunk}
            self.log.emit(
                "prediction",
                slices=[asdict(s) for s in actions],
                purpose=purpose,
                **ids,
            )
            start = self.log.now()
            count = 0
            reason = "complete"
            post = None
            self.in_flight = True
            try:
                for i, s in enumerate(actions):
                    due = start + s.at_ms
                    delay = (due - self.log.now()) / 1000
                    deadline = perf_counter() + delay
                    while delay > 0 and not self.stop.is_set():
                        try:
                            await asyncio.wait_for(self.stop.wait(), delay)
                        except TimeoutError:
                            # Event-loop timers can wake early on Windows.
                            # Only a high-resolution deadline authorizes dispatch.
                            delay = deadline - perf_counter()
                    if self.stop.is_set():
                        reason = "interrupt"
                        break
                    if self.pending_speech and s.op not in ("wait", "up", "keyup"):
                        reason = "pending_speech"
                        self.stop.set()
                        break
                    if self.plan != plan_id or self.frame != frame_id:
                        self.stop.set()
                        reason = "stale"
                        break
                    if self.log.now() - due > late_ms:
                        reason = "late"
                        self.stop.set()
                        break
                    release = _transition(self.held, s)
                    action_id = f"{self.chunk}.{i}"
                    size = getattr(self.adapter, "size", None)
                    px = (
                        point(s.value, size)
                        if s.op in ("click", "move") and isinstance(size, tuple)
                        else None
                    )
                    self.log.emit(
                        "dispatch",
                        action_id=action_id,
                        source="agent",
                        slice_id=i,
                        due_ms=due,
                        op=s.op,
                        value=s.value,
                        pixel_xy=px,
                        **ids,
                    )
                    if s.op != "wait":
                        await self._io("send", self.adapter.send, s.op, s.value)
                    if release is not None:
                        self.held.remove(release)
                    count += 1
                    self.log.emit(
                        "ack", source="agent", slice_id=i, action_id=action_id, **ids
                    )
                if not self.stop.is_set():
                    post = await self._capture()
                if self.stop.is_set() and reason == "complete":
                    reason = "interrupt"
                    post = None
            except BaseException:
                self.stop.set()
                reason = "unknown"
                raise
            finally:
                self.in_flight = False
                if self.stop.is_set():
                    await self.release()
                detail = dict(
                    executed_count=count,
                    cancelled_from=count if count < len(actions) else None,
                    post_frame_id=post,
                    stop_reason=reason,
                    held_after=sorted(self.held),
                    **ids,
                )
                self.log.emit("chunk_end", **detail)
                if receipt is not None:
                    receipt.update(
                        {
                            k: detail[k]
                            for k in (
                                "chunk_id",
                                "cancelled_from",
                                "held_after",
                                "stop_reason",
                            )
                        }
                    )
            return count
