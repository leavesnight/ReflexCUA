"""Trusted streaming ASR events. Partial text can stop, never resume."""


class SpeechGate:
    def __init__(self, session):
        self.session = session
        self.seen = set()
        self.partial_stops = set()

    async def accept(self, turn, text, *, speaker, final):
        if speaker not in ("user", "agent", "system", "unknown"):
            raise ValueError("invalid speaker")
        if speaker in ("agent", "system") or turn in self.seen:
            return "ignore"
        words = text.strip().strip("。！？!?，,").lower()
        if not words:
            return "ignore"
        stop = words in (
            "停",
            "停下",
            "停止",
            "等一下",
            "暂停",
            "stop",
            "pause",
            "取消",
            "我来",
            "我来操作",
        )
        if not final and not stop:
            return "buffer"
        if not final and turn in self.partial_stops:
            return "ignore"
        if final:
            self.seen.add(turn)
        if turn in self.partial_stops and stop and words not in ("我来", "我来操作"):
            return "ignore"
        if not final:
            self.partial_stops.add(turn)
        if speaker == "unknown":
            kind = "pause"
        elif words in ("嗯", "嗯嗯", "好的", "好", "ok", "对"):
            kind = "backchannel"
        elif words in ("我来", "我来操作"):
            kind = "takeover"
        elif stop:
            kind = "cancel" if words == "取消" else "pause"
        else:
            kind = "correction"
        self.session.ex.log.emit(
            "speech", speaker=speaker, turn=turn, intent=kind, final=final
        )
        if kind != "backchannel":
            await self.session.interrupt(
                text if final else kind, "asr", kind == "takeover"
            )
        return kind
