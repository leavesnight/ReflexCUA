"""Incremental UTF-8 decoder for the five line-based CUA operations."""

import json
import re
from dataclasses import asdict

from core.action_chunk import QUOTE, Slice, validate

KEYS = {
    "select_all": "Control+a",
    "next": "Tab",
    "previous": "Shift+Tab",
    "enter": "Enter",
    "dismiss": "Escape",
    "rename": "F2",
}


def parse_line(text, policy=QUOTE):
    if (
        not isinstance(text, str)
        or not text
        or len(text.encode("utf8")) > 256
        or any(c in text for c in "\r\n\0")
    ):
        raise ValueError("invalid instruction line")
    if text == "END":
        return None
    if m := re.fullmatch(r"C ([0-9]{1,4}) ([0-9]{1,4})", text):
        result = Slice(0, "click", tuple(map(int, m.groups())))
    elif text.startswith("T "):
        result = Slice(0, "type", json.loads(text[2:]))
    elif text.startswith("K ") and text[2:] in KEYS:
        result = Slice(0, "hotkey", KEYS[text[2:]])
    elif m := re.fullmatch(r"W ([0-9]{1,4})", text):
        result = Slice(int(m[1]), "wait")
    else:
        raise ValueError("unknown instruction")
    validate([result], policy)
    return result


class Decoder:
    def __init__(self, policy=QUOTE, max_lines=32):
        self.policy = policy
        self.max_lines = max_lines
        self.seq = 0
        self.closed = False
        self.buf = b""

    def feed(self, fragment):
        if self.closed or type(fragment) is not bytes or len(fragment) > 8192:
            raise ValueError("invalid stream")
        self.buf += fragment
        batch = []
        try:
            while b"\n" in self.buf:
                raw, self.buf = self.buf.split(b"\n", 1)
                if self.seq >= self.max_lines:
                    raise ValueError("too many actions")
                action = parse_line(raw.decode("utf8").removesuffix("\r"), self.policy)
                self.seq += 1
                batch.append((self.seq, action))
                if action is None:
                    self.closed = True
                    if self.buf:
                        raise ValueError("data after END")
            if len(self.buf) > 256:
                raise ValueError("instruction too long")
        except ValueError:
            self.closed = True
            raise
        return batch

    def finish(self):
        self.closed = True
        if self.buf or self.seq == 0:
            raise ValueError("incomplete instruction")


def bind(action, plan, frame):
    return {"plan_id": plan, "frame_id": frame, "actions": [asdict(action)]}
