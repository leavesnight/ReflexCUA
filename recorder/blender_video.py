"""Annotate an existing, verified Blender run using video_frame.capture_ms."""

import argparse
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from recorder.evidence import read_episode, require

BG = "#0b1626"
PANEL = "#14263c"
INK = "#f1f6fc"
DIM = "#a1b6cd"
ACCENT = "#55e4ba"
AMBER = "#ffbd72"


@contextmanager
def output_movie(output):
    if output.exists():
        raise FileExistsError(output)
    writer = imageio_ffmpeg.write_frames(
        str(output),
        (1664, 936),
        fps=24,
        codec="libx264",
        macro_block_size=1,
        output_params=[
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-movflags",
            "+faststart",
            "-an",
        ],
    )
    writer.send(None)
    try:
        yield writer
    finally:
        writer.close()


def render_segment(
    root, frames, clicks, writer, face, *, scene, platform, steps, decorate, warning
):
    start = steps[0][0]
    require([e["index"] for e in frames] == list(range(len(frames))), "frame order")
    count = 0
    with closing(
        imageio_ffmpeg.read_frames(str(root / "screen.mp4"), pix_fmt="rgb24")
    ) as source:
        require(next(source)["size"] == (1280, 800), "wrong video size")
        for i, (frame, event) in enumerate(zip(source, frames, strict=True)):
            t = event["capture_ms"]
            if t < start:
                continue
            page = Image.new("RGB", (1664, 936), BG)
            page.paste(Image.frombytes("RGB", (1280, 800), frame), (20, 82))
            draw = ImageDraw.Draw(page)

            def text(x, y, label, size=22, color=INK, anchor="lm", d=draw):
                d.text((x, y), label, font=face(size), fill=color, anchor=anchor)

            text(24, 40, "ReflexCUA", 34, ACCENT)
            text(232, 41, "Blender    /    " + scene, 29)
            text(1640, 42, platform, 23, DIM, "rm")
            draw.rounded_rectangle((1320, 82, 1644, 882), 16, PANEL)
            current = max(j for j, step in enumerate(steps) if step[0] <= t)
            for j, (_, title, detail) in enumerate(steps):
                y = 124 + 94 * j
                color = AMBER if j == warning else ACCENT
                if current == j:
                    draw.rounded_rectangle((1332, y - 24, 1632, y + 57), 10, "#223c56")
                text(1347, y, f"{j + 1:02}", 20, color if j <= current else DIM)
                text(1390, y, title, 23, INK if j <= current else DIM)
                text(1390, y + 34, detail, 17, color if current == j else DIM)
            for r in clicks:
                dt = t - r["timestamp_ms"]
                if 0 <= dt < 575:
                    x, y = r["pixel_xy"]
                    radius = 12 + int(dt * 0.035)
                    draw.ellipse(
                        (
                            x + 20 - radius,
                            y + 82 - radius,
                            x + 20 + radius,
                            y + 82 + radius,
                        ),
                        outline="white",
                        width=3,
                    )
            decorate(draw, text, t, current)
            text(1640, 909, f"{(t - start) / 1000:05.2f} s", 20, INK, "rm")
            end = frames[i + 1]["capture_ms"] if i + 1 < len(frames) else t + 1600
            buf = page.tobytes()
            for _ in range(round((end - start) * 24 / 1000) - count):
                writer.send(buf)
                count += 1
    require(
        count and frames[-1]["capture_ms"] >= steps[-1][0],
        "end of recording missing, use --showcase",
    )


def render(root, output, font):
    meta, events, verdict = read_episode(root)
    require(
        meta["task"] == "blender" and verdict["passed"],
        "need a passing Blender episode",
    )
    if output.exists():
        raise FileExistsError(output)

    @lru_cache
    def face(size):
        return ImageFont.truetype(str(font), size)

    def times(kind):
        return [e for e in events if e["type"] == kind]

    frames = times("video_frame")
    require([e["index"] for e in frames] == list(range(len(frames))), "frame order")
    keys = times("dispatch")
    start = next(e["timestamp_ms"] for e in keys if e["value"] == "KP_1") - 240
    checkpoints = {e["name"]: e["timestamp_ms"] for e in times("checkpoint")}
    stopped = times("release_check")[0]["timestamp_ms"]
    down = next(e["timestamp_ms"] for e in keys if e["op"] == "down")
    restore = next(
        e["timestamp_ms"]
        for e in keys
        if e["value"] == "KP_1" and e["timestamp_ms"] > stopped
    )
    scale = next(e["timestamp_ms"] for e in keys if e["value"] == "s")
    undo = next(e["timestamp_ms"] for e in keys if e["value"] == "Control+z")
    sizes = verdict["evidence"]["boxes_xywh"]
    mask = verdict["mask"]
    steps = [
        (start, "切到正视图", "小键盘 1"),
        (down, "中键拖动", "开始旋转视角"),
        (stopped, "收到停止指令", "中键已释放，旧计划失效"),
        (restore, "新计划接手", "重新切到正视图"),
        (scale, "立方体放大两倍", "S → 2 → Enter"),
        (undo, "撤销缩放", "Ctrl + Z"),
    ]
    source = imageio_ffmpeg.read_frames(str(root / "screen.mp4"), pix_fmt="rgb24")
    require(next(source)["size"] == (1280, 800), "video resolution")
    count = 0
    with output_movie(output) as writer, closing(source):
        for i, (raw, e) in enumerate(zip(source, frames, strict=True)):
            t = e["capture_ms"]
            if t < start:
                continue
            page = Image.new("RGB", (1664, 936), BG)
            page.paste(Image.frombytes("RGB", (1280, 800), raw), (20, 82))
            d = ImageDraw.Draw(page)

            def text(x, y, label, size=23, color=INK, anchor="lm", *, draw=d):
                draw.text((x, y), label, font=face(size), fill=color, anchor=anchor)

            text(24, 40, "ReflexCUA", 34, ACCENT)
            text(236, 41, "Blender    /    视角打断与恢复", 28)
            text(1640, 42, "Ubuntu  ·  VirtualBox    /    GUI", 23, DIM, "rm")
            d.rounded_rectangle((1320, 82, 1644, 882), 16, PANEL)
            current = max(j for j, step in enumerate(steps) if step[0] <= t)
            for j, (_, label, sub) in enumerate(steps):
                y = 124 + 95 * j
                color = AMBER if j == 2 else ACCENT
                if current == j:
                    d.rounded_rectangle((1333, y - 24, 1630, y + 57), 10, "#223c56")
                text(1348, y, f"{j + 1:02}", 20, color if j <= current else DIM)
                text(1390, y, label, 23, INK if j <= current else DIM)
                text(1390, y + 34, sub, 17, color if j == current else DIM)
            text(1347, 702, "动作分片", 21)
            for j, bit in enumerate(mask):
                x = 1347 + 46 * j
                d.rounded_rectangle(
                    (x, 731, x + 37, 748),
                    5,
                    ACCENT if t >= stopped and bit else "#415871",
                )
            if t >= stopped:
                text(1347, 779, f"执行 {sum(mask)}/6 片  ·  未补发", 20, ACCENT)
            evidence = [name for name, ts in checkpoints.items() if ts <= t]
            if evidence:
                name = evidence[-1]
                text(1347, 839, f"上次测宽   {sizes[name][2]} px", 21, INK)
            if t >= checkpoints["undone"]:
                text(
                    24,
                    909,
                    "已核验    /    撤销后轮廓恢复，旧计划后续派发 0 次",
                    20,
                    ACCENT,
                )
            else:
                text(
                    24,
                    909,
                    "原窗口录制    /    文字信号打断    /    时间取自采集日志",
                    19,
                    DIM,
                )
            text(1640, 909, f"{(t - start) / 1000:05.2f} s", 20, INK, "rm")
            end = frames[i + 1]["capture_ms"] if i + 1 < len(frames) else t + 1600
            copies = round((end - start) * 24 / 1000) - count
            buf = page.tobytes()
            for _ in range(copies):
                writer.send(buf)
                count += 1
    require(count > 0, "no recorded frames")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("episode", type=Path)
    p.add_argument("--font", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    render(args.episode, args.output, args.font)
