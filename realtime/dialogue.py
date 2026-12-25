"""Reproducible, local speech inputs for the isolated CUA fixtures. No microphone."""

import argparse
import asyncio
import hashlib
import json
import re
import wave
from pathlib import Path

from realtime.asr import RATE, wav_blocks
from realtime.playback import QUANTUM, play_reference
from realtime.voice import active, recognize
from recorder.audio import AudioTracks
from recorder.evidence import asset, load, require

SCRIPTS = {
    "quote": {
        "request": "第一项九十元，第二项一百八十元，帮我导出报价单。",
        "progress": "两项报价已填好。",
        "pending": "我现在准备导出报价单。",
        "interrupt": "把第一项改成八十五元。",
        "confirm": "好的，第一项改成八十五元，第二项不变。",
    },
    "blender_color": {
        "request": "请把立方体的材质改成红色。",
        "progress": "调色板已打开。",
        "pending": "我准备继续处理红色的材质。",
        "interrupt": "把红色改成蓝色。",
        "confirm": "好的，改成蓝色。",
    },
}


def speaker(key):
    return "user" if key in ("request", "interrupt") else "agent"


def prepare(root):
    """Test inputs from installed Windows OneCore voices, written directly to WAV."""
    import win32com.client as com

    category = com.Dispatch("SAPI.SpObjectTokenCategory")
    category.SetId(
        r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices", False
    )
    tokens = {
        t.Id.split("_")[-1]: t for t in category.EnumerateTokens() if "_zhCN_" in t.Id
    }
    voices = {"user": "HuihuiM", "agent": "KangkangM"}
    require(
        all(n in tokens for n in voices.values()),
        "install Windows Mandarin Huihui and Kangkang voices",
    )
    root.mkdir(parents=True, exist_ok=False)
    digest = {}
    for task, script in SCRIPTS.items():
        for key, text in script.items():
            path = root / f"{task}-{key}.wav"
            voice = com.Dispatch("SAPI.SpVoice")
            stream = com.Dispatch("SAPI.SpFileStream")
            stream.Format.Type = 18  # SAFT16kHz16BitMono
            stream.Open(str(path.resolve()), 3, False)
            try:
                voice.Voice = tokens[voices[speaker(key)]]
                voice.AudioOutputStream = stream
                voice.Speak(text, 16)  # SVSFIsNotXML
            finally:
                stream.Close()
            digest[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / "fixtures.json").write_text(
        json.dumps(
            {"voices": voices, "text": SCRIPTS, "sha256": digest},
            ensure_ascii=False,
            indent=2,
        ),
        "utf8",
    )


def pcm(path):
    with wave.open(str(path), "rb") as src:
        require(
            (
                src.getnchannels(),
                src.getframerate(),
                src.getsampwidth(),
                src.getcomptype(),
            )
            == (1, RATE, 2, "NONE")
            and 0 < src.getnframes() <= 30 * RATE,
            "invalid speech format",
        )
        data = src.readframes(src.getnframes())
        require(len(data) == src.getnframes() * 2, "truncated speech input")
        return data


def injection_time(data):
    """Start the scripted interruption in an active stretch of digital output."""
    width = 2 * QUANTUM
    energy = [active(data[i : i + width]) for i in range(0, len(data), width)]
    for i in range(48, len(energy) - 30):
        if all(energy[i : i + 16]):
            # Centre the first voiced input block inside the spoken window.
            return (i + 8) / 100
    raise ValueError("no usable speech overlap window")


class Dialogue:
    def __init__(self, folder, task, engine, correction=None):
        manifest = load(folder, "fixtures.json")
        self.script = SCRIPTS[task]
        self.files = {}
        self.engine = engine
        self.external = correction is not None
        for key, text in self.script.items():
            name = f"{task}-{key}.wav"
            path = asset(folder, name)
            require(
                manifest["text"][task][key] == text
                and hashlib.sha256(path.read_bytes()).hexdigest()
                == manifest["sha256"][name],
                "speech fixture changed",
            )
            self.files[key] = path
        if self.external:
            self.files["interrupt"] = correction
        self.inputs = {k: pcm(p) for k, p in self.files.items()}
        self.delay = injection_time(self.inputs["pending"])
        correction_pcm = self.inputs["interrupt"]
        width = 2 * QUANTUM
        lead = next(
            (
                i
                for i in range(0, len(correction_pcm), width)
                if active(correction_pcm[i : i + width])
            ),
            None,
        )
        require(
            lead is not None and lead <= RATE * 2 * 0.32,
            "trim initial silence in correction WAV",
        )
        self.delay -= lead / (2 * RATE)

    def start(self, session, root):
        self.session = session
        self.tracks = AudioTracks(root, session.ex.log, ("user", "agent"))

    def finish(self):
        return self.tracks.close()

    def mark(self, key, begin, *, cut=False, transcript=None, plan_id=None):
        who = speaker(key)
        segments = self.tracks.segments[who][begin:]
        require(segments, "empty speaking turn")
        source = (
            "supplied_wav" if key == "interrupt" and self.external else "synthetic_tts"
        )
        self.session.ex.log.emit(
            "utterance",
            role=key,
            speaker=who,
            origin=source,
            plan_id=self.session.ex.plan if plan_id is None else plan_id,
            content=None if cut else (transcript or self.script[key]),
            truncated=cut,
            start_ms=segments[0]["start_ms"],
            end_ms=segments[-1]["end_ms"],
            offset_samples=segments[0]["offset_samples"],
            samples=sum(s["samples"] for s in segments),
        )

    async def request(self):
        log = self.session.ex.log
        origin = log.now()
        async for n, block in wav_blocks(self.files["request"]):
            self.tracks.append(
                "user", origin + n * 1000 / RATE, block, active=active(block)
            )
        self.mark("request", 0)
        log.emit("goal", goal=self.script["request"], plan_id=self.session.ex.plan)

    async def say(self, key):
        start = len(self.tracks.segments["agent"])
        out = await play_reference(
            self.session, self.session.ex.plan, self.inputs[key], tracks=self.tracks
        )
        cut = key == "pending"
        require(
            out["reason"] == ("revoked" if cut else "complete"),
            "unexpected playback termination: " + out["reason"],
        )
        self.mark(key, start, cut=cut, plan_id=out["plan_id"])
        return out

    async def correct(self, pending=None):
        session = self.session
        ex = session.ex
        await self.say("progress")
        begin = len(self.tracks.segments["user"])
        async with asyncio.TaskGroup() as group:
            speech = group.create_task(self.say("pending"))
            await asyncio.sleep(self.delay - 0.10)
            if pending is not None:
                queued = group.create_task(session.step(pending))
            await asyncio.sleep(0.10)
            require(
                session.playback_active and (pending is None or ex.in_flight),
                "lost interruption window",
            )
            result = await recognize(
                session,
                self.engine,
                wav_blocks(self.files["interrupt"]),
                turn=2,
                tracks=self.tracks,
                keep_text=True,
            )
        raw = result["transcript"]
        self.mark("interrupt", begin, transcript=raw)
        if pending is not None:
            require(
                queued.result()["executed_count"] == 0
                and queued.result()["stop_reason"] == "interrupt",
                "pending action escaped",
            )
        spoken = speech.result()
        require(
            0 < spoken["played_samples"] < spoken["requested_samples"],
            "missing speech cancellation",
        )
        # The fixture only knows one valid correction. Never resume on other words.
        match = re.sub(r"[。！？，,.\s]+", "", raw)
        require(
            result["intent"] == "correction"
            and match == self.script["interrupt"].rstrip("。")
            and ex.stop.is_set()
            and not session.pending_speech
            and not ex.held
            and session.owner == "paused",
            f"correction unconfirmed ({raw!r})",
        )
        ex.log.emit("goal", goal=raw, plan_id=ex.plan)
        return result["intent"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", type=Path, required=True)
    prepare(parser.parse_args().prepare)
