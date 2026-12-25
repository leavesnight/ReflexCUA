"""Speech activity can inhibit dispatch. Only trusted operator controls can resume it."""

import re

STOP = frozenset(
    ("停", "停下", "停止", "等一下", "暂停", "stop", "pause", "先停一下", "别点")
)
CANCEL = frozenset(("取消", "算了", "不用了", "cancel"))
TAKEOVER = frozenset(("我来", "我来操作", "让我来", "我接管"))
ACK = frozenset(("嗯", "嗯嗯", "好的", "好", "ok", "对", "嗯对"))


class SpeechGate:
    def __init__(self, session, *, keep_text=True):
        self.session = session
        self.keep_text = keep_text
        self.seen = set()
        self.early = {}

    async def accept(self, turn, text, *, speaker, final):
        if (
            speaker not in ("user", "agent", "system", "unknown")
            or type(turn) is not int
            or turn < 0
            or type(text) is not str
            or len(text) > 256
            or type(final) is not bool
        ):
            raise ValueError("invalid transcription")
        if speaker in ("agent", "system") or turn in self.seen:
            return "ignore"
        words = re.sub(r"[\s。！？!?，,.]+", "", text).lower()
        if not final:
            self.session.pending_speech.add(turn)
            if turn in self.early:
                return "ignore"
        else:
            self.seen.add(turn)
            self.session.pending_speech.discard(turn)
        if speaker == "unknown":
            kind = "pause"
        elif words in CANCEL:
            kind = "cancel"
        elif words in TAKEOVER:
            kind = "takeover"
        elif words in STOP or words.startswith(
            ("等一下", "先停一下", "停一下", "先别点", "不要提交")
        ):
            kind = "pause"
        elif not final:
            return "buffer"
        elif not words:
            return "ignore"
        elif words in ACK:
            kind = "backchannel"
        elif words.startswith(("改", "换", "请把", "把", "调整", "change", "replace")):
            kind = "correction"
        else:
            kind = "pause"
        prior = self.early.pop(turn, None)
        if not final:
            self.early[turn] = kind
        self.session.ex.log.emit(
            "speech", speaker=speaker, turn=turn, intent=kind, final=final
        )
        if prior == kind:
            return "ignore"
        if kind != "backchannel":
            if kind == "cancel":
                self.session.cancelled = True
            await self.session.interrupt(
                text if final and self.keep_text else kind, "asr", kind == "takeover"
            )
        return kind
