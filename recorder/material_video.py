"""Compare two goal changes using recorded Blender frames and event times."""

import argparse
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from recorder.blender_video import ACCENT, AMBER, BG, DIM, INK, PANEL, output_movie
from recorder.evidence import read_episode, require
from tasks.blender.material import BLUE, RED, measure


def segment(root, case, writer, face):
    meta, rows, verdict = read_episode(root)
    require(
        meta["task"] == "blender_color" and meta["case"] == case and verdict["passed"],
        "need a passing material episode",
    )
    proof = measure(root, case, rows)
    before = case == "before"
    scene = "01    点击红色前改口" if before else "02    点击红色后改口"

    def events(kind):
        return [r for r in rows if r["type"] == kind]

    frames = events("video_frame")
    require([e["index"] for e in frames] == list(range(len(frames))), "frame order")
    shots = {r["name"]: r["timestamp_ms"] for r in events("material_check")}
    clicks = [r for r in events("dispatch") if r["op"] == "click"]
    aim = next(
        r["timestamp_ms"]
        for r in events("dispatch")
        if r["op"] == "move" and tuple(r["pixel_xy"]) == RED
    )
    blue = next(r["timestamp_ms"] for r in clicks if tuple(r["pixel_xy"]) == BLUE)
    correction = events("speech")[0]["timestamp_ms"]
    start = max(shots["ready"], aim - 1000)
    steps = [
        (start, "目标是红色", "定位材质色盘"),
        (
            shots["requested"],
            "等待点击" if before else "红色已生效",
            "等待旧指令派发" if before else "立方体与色块均为红色",
        ),
        (correction, "用户改口", "“改成蓝色”"),
        (
            shots["resumed"],
            "重新检查画面",
            "取消了红色点击" if before else "确认当前为红色",
        ),
        (blue, "只点一次蓝色", "新计划执行"),
        (shots["finished"], "通过验收", "立方体与色块均为蓝色"),
    ]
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
            text(1640, 42, "Ubuntu  ·  VirtualBox    /    GUI", 23, DIM, "rm")
            draw.rounded_rectangle((1320, 82, 1644, 882), 16, PANEL)
            current = max(j for j, step in enumerate(steps) if step[0] <= t)
            for j, (_, title, detail) in enumerate(steps):
                y = 124 + 94 * j
                color = AMBER if j == 2 else ACCENT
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
            text(1347, 701, "实际派发次数", 20, DIM)
            for j, (point, label, color) in enumerate(
                ((RED, "红色", "#ff7971"), (BLUE, "蓝色", "#74aaff"))
            ):
                total = sum(
                    tuple(r["pixel_xy"]) == point and r["timestamp_ms"] <= t
                    for r in clicks
                )
                x = 1348 + j * 144
                draw.rounded_rectangle((x, 737, x + 20, 757), 5, color)
                text(x + 31, 746, f"{label}   {total}", 23)
            text(
                1347,
                829,
                "旧计划后续派发   0 次"
                if current == 5
                else ("旧计划已失效" if t >= correction else "执行原计划"),
                21,
                ACCENT if current == 5 else DIM,
            )
            if current == 5:
                color = proof["evidence"]["finished"]
                text(
                    24,
                    909,
                    f"截图复核    /    表面 RGB {tuple(color['face_rgb'])}    /    材质色块 RGB {tuple(color['swatch_rgb'])}",
                    20,
                    ACCENT,
                )
            else:
                text(
                    24,
                    909,
                    "界面实录    /    以转写事件模拟改口    /    白圈表示点击    /    略去启动和材质加载",
                    19,
                    DIM,
                )
            text(1640, 909, f"{(t - start) / 1000:05.2f} s", 20, INK, "rm")
            end = frames[i + 1]["capture_ms"] if i + 1 < len(frames) else t + 1600
            buf = page.tobytes()
            for _ in range(round((end - start) * 24 / 1000) - count):
                writer.send(buf)
                count += 1
    require(
        count and frames[-1]["capture_ms"] >= shots["finished"],
        "end of recording missing, use --showcase",
    )


def render(batch, output, font):
    @lru_cache
    def face(size):
        return ImageFont.truetype(str(font), size)

    with output_movie(output) as writer:
        for case in ("before", "after"):
            segment(batch / case, case, writer, face)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, required=True)
    args = parser.parse_args()
    render(args.batch, args.output, args.font)
