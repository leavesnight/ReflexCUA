"""Separate trusted controls from the narrow agent request protocol."""

from core.action_chunk import Slice, validate


def decode(request):
    if type(request) is not dict or set(request) != {"plan_id", "frame_id", "actions"}:
        raise ValueError("expected plan_id, frame_id and actions")
    if any(
        type(request[k]) is not int or request[k] < 1 for k in ("plan_id", "frame_id")
    ):
        raise ValueError("invalid epoch")
    raw = request["actions"]
    if type(raw) is not list or not 1 <= len(raw) <= 128:
        raise ValueError("bad action count")
    actions = []
    for row in raw:
        if (
            type(row) is not dict
            or set(row) != {"at_ms", "op", "value"}
            or type(row["at_ms"]) not in (int, float)
        ):
            raise ValueError("invalid slice")
        op, v = row["op"], row["value"]
        if op in ("move", "click"):
            if type(v) not in (tuple, list) or len(v) != 2:
                raise ValueError("expected coordinates")
            v = tuple(v)
        elif type(v) is not str:
            raise ValueError("expected key text")
        actions.append(Slice(row["at_ms"], op, v))
    validate(actions)
    return tuple(actions)


class Session:
    def __init__(self, executor):
        self.ex = executor
        self.owner = "agent"
        self.epoch = 0
        self.closed = False

    async def step(self, request):
        actions = decode(request)
        if self.closed or self.owner != "agent":
            raise PermissionError("no agent control")
        count = await self.ex.step(request["plan_id"], request["frame_id"], actions)
        return {
            "executed_count": count,
            "plan_id": self.ex.plan,
            "frame_id": self.ex.frame,
            "paused": self.ex.stop.is_set(),
        }

    async def interrupt(self, text, source="script_text", takeover=False):
        if self.closed:
            raise RuntimeError("closed")
        self.epoch += 1
        if takeover:
            self.owner = "human"
        self.ex.log.emit("ownership", owner=self.owner, epoch=self.epoch)
        await self.ex.interrupt(text, source)

    async def resume(self, *, human_release=False):
        if self.closed or (self.owner == "human" and not human_release):
            raise PermissionError("human release required")
        epoch = self.epoch
        frame = await self.ex.resume()
        if self.epoch != epoch:
            self.ex.stop.set()
            raise RuntimeError("interrupted during handoff")
        self.owner = "agent"
        self.ex.log.emit("ownership", owner=self.owner, epoch=epoch)
        return frame

    async def close(self):
        if self.closed:
            return
        self.closed = True
        self.epoch += 1
        self.ex.stop.set()
        async with self.ex.lock:
            await self.ex.release()
            self.ex.log.emit("closed", plan_id=self.ex.plan)
