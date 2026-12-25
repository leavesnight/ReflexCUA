"""Compare two goal changes using recorded Blender frames and event times."""

import argparse
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from recorder.blender_video import ACCENT, DIM, output_movie, render_segment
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

    def decorate(draw, text, t, current):
        text(1347, 701, "实际派发次数", 20, DIM)
        for j, (point, label, color) in enumerate(
            ((RED, "红色", "#ff7971"), (BLUE, "蓝色", "#74aaff"))
        ):
            total = sum(
                tuple(r["pixel_xy"]) == point and r["timestamp_ms"] <= t for r in clicks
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

    render_segment(
        root,
        frames,
        clicks,
        writer,
        face,
        scene=scene,
        platform="Ubuntu  ·  VirtualBox    /    GUI",
        steps=steps,
        decorate=decorate,
        warning=2,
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
