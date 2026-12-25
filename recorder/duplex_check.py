"""Validate the sampled screen, digital speech and cancellation against the event log."""

import csv
import itertools
import json
import re
import subprocess

import imageio_ffmpeg

from realtime.asr import RATE
from realtime.dialogue import SCRIPTS, speaker
from realtime.playback import QUANTUM
from recorder.audio import activity_overlap
from recorder.duplex_media import (
    FPS,
    ROLES,
    STATES,
    activity,
    align,
    projection,
    read_pcm,
    sample_number,
)
from recorder.evidence import asset, load, require


def of(rows, kind):
    return [r for r in rows if r["type"] == kind]


def one(rows, kind):
    matches = of(rows, kind)
    require(len(matches) == 1, f"expected one {kind}")
    return matches[0]


def video(root, meta, rows):
    clock = load(root, "clock.json")
    timeline = load(root, "timeline.json")
    frames = of(rows, "video_frame")
    stamps = timeline["captured_ms"]
    origin = timeline["origin_ms"]
    duration = timeline["duration_ms"]
    sources = timeline["video_frame_sources"]
    require(
        timeline["clock"] == clock["clock"] == "perf_counter_ns"
        and type(clock["origin_ns"]) is int
        and clock["origin_ns"] > 0
        and meta["record_video"] is True
        and one(rows, "window")["title"].strip()
        and timeline["fps"] == FPS
        and len(frames) == len(stamps) >= 2
        and all(
            r["index"] == i
            and 0 <= r["capture_ms"] <= r["timestamp_ms"]
            and r["capture_ms"] - origin == stamps[i]
            for i, r in enumerate(frames)
        )
        and timeline["max_capture_gap_ms"]
        == max(b - a for a, b in itertools.pairwise(stamps))
        <= 1000
        and duration == len(sources) * 1000 / FPS
        and sources == list(projection(stamps, duration - 1e-6))
        and sources[-1] == len(stamps) - 1
        and all(
            origin <= r["timestamp_ms"] <= origin + duration
            for r in rows
            if r["type"]
            in {"dispatch", "ack", "interrupt", "resume", "goal", "transcript"}
        ),
        "invalid video timeline",
    )
    path = asset(root, "screen.mp4")
    # Decode both streams, not just the header. A single bounded process owns all
    # pipes, including on corrupt input or an early stop.
    probe = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-hide_banner",
            "-xerror",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mov",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-progress",
            "pipe:1",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=False,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=120,
    )
    header = probe.stderr.partition("Stream mapping:")[0]
    streams = [s for s in header.splitlines() if "Stream #0:" in s]
    progress = dict(
        line.split("=", 1) for line in probe.stdout.splitlines() if "=" in line
    )
    spoken = meta["capture_profile"] == "duplex/1"
    geometry = f"{meta['width']}x{meta['height']}"
    require(
        probe.returncode == 0
        and progress.get("progress") == "end"
        and int(progress["frame"]) == len(sources)
        and abs(int(progress["out_time_us"]) / 1000 - duration) < 100
        and len(streams) == 1 + int(spoken)
        and "Video: h264" in streams[0]
        and f", {geometry}," in streams[0]
        and f", {FPS} fps" in streams[0]
        and (
            not spoken
            or "Audio: aac" in streams[1]
            and f"{RATE} Hz, mono" in streams[1]
        ),
        "unexpected or damaged MP4 stream",
    )
    return timeline


def audio(root, rows, timeline):
    meta = load(root, "audio.json")
    origin = timeline["origin_ms"]
    count = timeline["audio_samples"]
    segments = meta["segments"]
    turns = of(rows, "utterance")
    require(
        meta["format"] == "s16le mono"
        and meta["rate"] == timeline["audio_rate"] == RATE
        and count == sample_number(timeline["duration_ms"])
        and meta["missing"] == ["system"]
        and not segments["system"]
        and timeline["tracks"] == {r: f"audio/{r}.wav" for r in ROLES}
        and meta["activity_overlap_ms"]
        == activity_overlap(segments["user"], segments["agent"])
        and meta["activity_overlap_ms"]
        and all(r["track"] in ROLES for r in of(rows, "audio")),
        "invalid dual tracks",
    )
    tracks = {}
    for role in ROLES:
        blocks = segments[role]
        emitted = [r for r in of(rows, "audio") if r["track"] == role]
        require(
            len(blocks) == len(emitted) > 0
            and all(
                block
                == {
                    k: v
                    for k, v in r.items()
                    if k not in ("type", "seq", "track", "source", "timestamp_ms")
                }
                for block, r in zip(blocks, emitted, strict=True)
            ),
            "audio segments disagree with event log",
        )
        samples = sum(s["samples"] for s in blocks)
        require(samples <= count, "audio exceeds recording")
        packed = read_pcm(asset(root, role + ".wav"), samples)
        tracks[role] = align(packed, blocks, origin, count)
        require(
            tracks[role] == read_pcm(asset(root, timeline["tracks"][role]), count),
            "aligned PCM changed",
        )
        offset = 0
        for turn in (r for r in turns if r["speaker"] == role):
            stop = offset + turn["samples"]
            source = [s for s in blocks if offset <= s["offset_samples"] < stop]
            require(
                source
                and turn["offset_samples"] == offset
                and turn["start_ms"] == source[0]["start_ms"]
                and turn["end_ms"] == source[-1]["end_ms"]
                and source[-1]["offset_samples"] + source[-1]["samples"] == stop
                and any(s["active"] for s in source)
                and abs(
                    sample_number(turn["end_ms"] - turn["start_ms"]) - turn["samples"]
                )
                == 0,
                "utterance does not cover contiguous audio",
            )
            offset = stop
        require(offset == samples, "unassigned audio")
    spans = activity(tracks)
    require(
        spans == timeline["speech_activity"]
        and {s["state"] for s in spans} == set(STATES),
        "speech activity missing or changed",
    )


def playback(rows):
    starts, ends = of(rows, "playback_start"), of(rows, "playback_end")
    turns = [r for r in of(rows, "utterance") if r["speaker"] == "agent"]
    require(len(starts) == len(ends) == len(turns) == 3, "missing digital speech")
    total = 0
    for begin, end, turn in zip(starts, ends, turns, strict=True):
        acks = of(rows[begin["seq"] : end["seq"] - 1], "playback_ack")
        n = turn["samples"]
        total += len(acks)
        require(
            begin["plan_id"] == turn["plan_id"] == end["plan_id"]
            and begin["output"] == "digital"
            and begin["rate"] == RATE
            and begin["requested_samples"] == end["requested_samples"]
            and begin["seq"] < end["seq"] < turn["seq"]
            and end["played_samples"] == n
            and all(r["plan_id"] == turn["plan_id"] for r in acks)
            and [r["played_samples"] for r in acks] == [*range(QUANTUM, n, QUANTUM), n]
            and (
                end["reason"] == "revoked" and n < end["requested_samples"]
                if turn["truncated"]
                else end["reason"] == "complete" and n == end["requested_samples"]
            ),
            "unconfirmed or mistimed digital speech",
        )
    require(total == len(of(rows, "playback_ack")), "orphan playback receipt")


def check_dialogue(root, meta, rows, verdict, timeline):
    audio(root, rows, timeline)
    playback(rows)
    task = meta["task"]
    script = SCRIPTS[task]
    turns = of(rows, "utterance")
    require([r["role"] for r in turns] == list(script), "unexpected dialogue roles")
    supplied = turns[3]["origin"] == "supplied_wav"
    require(
        timeline["dialogue_source"]
        == ("synthetic_tts_with_supplied_correction" if supplied else "synthetic_tts"),
        "speech provenance changed",
    )
    for turn, plan in zip(turns, [1, 1, 1, 2, 2], strict=True):
        k = turn["role"]
        require(
            turn["speaker"] == speaker(k)
            and turn["plan_id"] == plan
            and turn["origin"]
            == ("supplied_wav" if k == "interrupt" and supplied else "synthetic_tts")
            and turn["truncated"] is (k == "pending")
            and (
                turn["content"] is None
                if k == "pending"
                else re.sub(r"[。！？，,.\s]+", "", turn["content"])
                == re.sub(r"[。！？，,.\s]+", "", script[k])
            ),
            "unexpected transcript or speaker",
        )
    seen, hold, cut, stop, final, intent, resume, stale = [
        one(rows, k)
        for k in (
            "speech_activity",
            "speech_hold",
            "interrupt",
            "stopped",
            "transcript",
            "speech",
            "resume",
            "rejected",
        )
    ]
    goals = of(rows, "goal")
    speech = turns[3]
    require(
        seen["seq"]
        < hold["seq"]
        < cut["seq"]
        < stop["seq"]
        < final["seq"]
        < intent["seq"]
        < speech["seq"]
        < resume["seq"]
        < stale["seq"]
        and seen["turn"] == hold["turn"] == final["turn"] == intent["turn"] == 2
        and speech["start_ms"]
        <= seen["audio_ms"]
        < turns[2]["end_ms"]
        <= cut["timestamp_ms"]
        and turns[2]["start_ms"] < speech["start_ms"] < speech["end_ms"]
        and turns[4]["start_ms"] >= resume["timestamp_ms"]
        and cut["source"] == final["source"] == "asr"
        and stale["plan_id"] == 1
        and final["final"] is True
        and final["text"] == speech["content"]
        and intent["intent"] == "correction"
        and intent["final"] is True
        and [(g["goal"], g["plan_id"]) for g in goals]
        == [(turns[0]["content"], 1), (speech["content"], 2)]
        and goals[0]["seq"] < of(rows, "dispatch")[0]["seq"]
        and speech["seq"] < goals[1]["seq"] < resume["seq"]
        and not any(
            r["plan_id"] == 1 and r["seq"] > cut["seq"]
            for r in of(rows, "playback_ack")
        ),
        "interruption or goal change not confirmed",
    )
    require(verdict["passed"] is True, "task failed")
    if task == "quote":
        with asset(root, "artifacts/quote.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            require(
                list(csv.reader(f))
                == verdict["evidence"]
                == [["sku", "price"], ["A", "85"], ["B", "180"]],
                "quote result changed",
            )
        cancelled = [
            r for r in of(rows, "chunk_end") if r["stop_reason"] == "interrupt"
        ]
        require(
            len(cancelled) == 1
            and cancelled[0]["executed_count"] == 0
            and len(list((root / "artifacts").glob("*.csv"))) == 1
            and one(rows, "submit")["seq"] > turns[4]["seq"]
            and one(rows, "submit")["plan_id"] == 2
            and of(rows, "dispatch")[-1]["seq"] > turns[4]["seq"],
            "missing or premature submission",
        )
        queued = next(
            r
            for r in of(rows, "prediction")
            if r["chunk_id"] == cancelled[0]["chunk_id"]
        )
        require(
            queued["seq"] < cut["seq"]
            and len(queued["slices"]) == 1
            and queued["slices"][0]["op"] == of(rows, "dispatch")[-1]["op"] == "click"
            and queued["slices"][0]["value"] == of(rows, "dispatch")[-1]["value"],
            "expected pending submit",
        )
    else:
        from tasks.blender.material import measure

        require(
            json.loads(json.dumps(measure(root, meta["case"], rows))) == verdict,
            "Blender evidence changed",
        )
