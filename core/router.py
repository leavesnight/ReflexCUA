"""Only the caller may commit. Planners receive immutable observations."""

import asyncio
from enum import Enum
from time import perf_counter

from core.timing import Schedule


class Result(Enum):
    OK = "success"
    MISS = "confirmed_no_effect"
    RECOVER = "needs_recovery"
    UNKNOWN = "unknown"


class Paused(RuntimeError):
    pass


class Router:
    def __init__(self, trace, planners, budget_s=3, *, preplan_ttl_s=3.0, stop=None):
        self.log = trace
        self.planners = planners
        self.start = 1
        self.streak = 0
        self.budget = budget_s
        self.ttl = preplan_ttl_s
        self.stop = stop

    def _current(self):
        if self.stop is not None and self.stop.is_set():
            raise Paused("revoked planning context")

    async def _plan(self, level, scene, excluded):
        self._current()
        proposal = self.planners[level](scene, frozenset(excluded))
        if self.stop is None:
            return await proposal
        task = asyncio.create_task(proposal)
        cancel = asyncio.create_task(self.stop.wait())
        try:
            await asyncio.wait([task, cancel], return_when=asyncio.FIRST_COMPLETED)
            self._current()
            return task.result()
        finally:
            for job in (task, cancel):
                if not job.done():
                    job.cancel()
            await asyncio.gather(task, cancel, return_exceptions=True)

    async def choose(self, level, scene, excluded):
        started = perf_counter()
        self.log.emit("plan_start", level=level)
        try:
            tile = await self._plan(level, scene, excluded)
        except (ValueError, TimeoutError, OSError) as exc:
            self.log.emit("planner_error", level=level, error=type(exc).__name__)
            tile = None
        self.log.emit(
            "candidate",
            level=level,
            tile=tile,
            elapsed_ms=(perf_counter() - started) * 1000,
        )
        return tile

    async def route(
        self, scene, inspect, commit, *, retry_safe=False, speculate=False, recover=None
    ):
        async with asyncio.timeout(self.budget):
            return await self._route(
                scene, inspect, commit, retry_safe, speculate, recover
            )

    async def _route(self, scene, inspect, commit, retry_safe, speculate, recover):
        pending = None
        excluded = set()
        schedule = (
            speculate
            if isinstance(speculate, Schedule)
            else Schedule("parallel" if speculate else "serial")
        )
        start_at = {"serial": None, "parallel": self.start, "after_miss": 2}[
            schedule.mode
        ]
        wake = asyncio.Event()
        draft_ms = None
        used = False
        started = perf_counter()
        self.log.emit(
            "route_start", mode=schedule.mode, reason=schedule.reason, level=self.start
        )

        async def warm():
            nonlocal draft_ms
            if schedule.delay_ms > 0:
                try:
                    await asyncio.wait_for(wake.wait(), schedule.delay_ms / 1000)
                except TimeoutError:
                    pass
            self.log.emit(
                "preplan", level=3, mode=schedule.mode, delay_ms=schedule.delay_ms
            )
            t = perf_counter()
            try:
                return await self.choose(3, scene, ())
            finally:
                draft_ms = (perf_counter() - t) * 1000

        try:
            for level in range(self.start, 4):
                self._current()
                if retry_safe and level == start_at and level < 3:
                    expiry = perf_counter() + self.ttl
                    pending = asyncio.create_task(warm())
                    await asyncio.sleep(0)
                if level == 3:
                    needed = perf_counter()
                    self.log.emit("fallback_needed", low_ms=(needed - started) * 1000)
                reuse = False
                if level == 3 and pending:
                    # A real miss takes priority over any remaining delay.
                    wake.set()
                    tile = await pending
                    if perf_counter() > expiry:
                        self.log.emit("discard_preplan", reason="expired")
                        tile = await self.choose(level, scene, excluded)
                    elif type(tile) is int and tile in excluded:
                        tile = await self.choose(level, scene, excluded)
                    elif tile is not None:
                        reuse = True
                else:
                    tile = await self.choose(level, scene, excluded)
                if level == 3:
                    self.log.emit(
                        "fallback_ready", wait_ms=(perf_counter() - needed) * 1000
                    )
                if tile is None:
                    continue
                if type(tile) is not int or not 0 <= tile < 8 or tile in excluded:
                    raise Paused("invalid candidate")
                if await inspect() != scene:
                    raise Paused("stale observation")
                self._current()
                if reuse:
                    used = True
                    self.log.emit("reuse_preplan", level=level)
                result = await commit(level, tile)
                self.log.emit("outcome", level=level, tile=tile, result=result.value)
                if result == Result.OK:
                    self.streak = self.streak + 1 if level == self.start else 0
                    # Abstaining on a frame is not a failed attempt.
                    self.start = level if excluded else self.start
                    if self.streak >= 1 and level > 1:
                        self.start -= 1
                        self.streak = 0
                    self.log.emit("next_level", level=self.start)
                    return level
                if not retry_safe or result not in (Result.MISS, Result.RECOVER):
                    raise Paused("check receipt before retry")
                if result == Result.RECOVER and (
                    recover is None or not await recover()
                ):
                    raise Paused("rollback failed")
                if await inspect() != scene:
                    raise Paused("recovery mismatch")
                excluded.add(tile)
                self.streak = 0
            raise Paused("no verified candidate")
        finally:
            if pending:
                if not pending.done():
                    pending.cancel()
                    self.log.emit("cancel_preplan", level=3)
                # Consume the child's cancellation without swallowing caller cancellation.
                await asyncio.gather(pending, return_exceptions=True)
                if draft_ms is not None:
                    self.log.emit(
                        "preplan_cost", elapsed_ms=draft_ms, discarded=not used
                    )
