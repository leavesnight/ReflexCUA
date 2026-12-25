"""Show the verified Windows Blender drag and its three measured projections."""

import argparse
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from recorder.blender_video import ACCENT, AMBER, DIM, INK, output_movie, render_segment
from recorder.evidence import read_episode, require
from tasks.blender.stretch import measure


def render(root, output, font):
    meta, rows, verdict = read_episode(root)
    require(
        meta["task"] == "blender_stretch" and verdict["passed"],
        "need a verified stretch",
    )
    proof = measure(root, rows)
    boxes = proof["boxes"]
    frames = [r for r in rows if r["type"] == "video_frame"]
    clicks = [r for r in rows if r["type"] == "dispatch" and r["op"] == "click"]
    inspected = [r for r in rows if r["type"] == "projection"]
    drag = [r for r in rows if r["type"] == "dispatch" and r["op"] == "move"]
    when = drag[-1]["timestamp_ms"]
    stop = next(r["timestamp_ms"] for r in rows if r["type"] == "stopped")
    steps = [
        (frames[0]["capture_ms"], "切到顶视图", "测量原始立方体"),
        (clicks[2]["timestamp_ms"], "选择缩放工具", "定位红色 X 轴手柄"),
        (when, "沿 X 轴拉长", "完成第一次拖动"),
        (stop, "收到“停一下”", "取消第二次拉伸"),
        (clicks[3]["timestamp_ms"], "重新检查形状", "退出缩放工具，切换视角"),
        (inspected[-1]["timestamp_ms"], "三视图通过", "仅 X 方向变长"),
    ]

    @lru_cache
    def face(size):
        return ImageFont.truetype(str(font), size)

    def decorate(draw, text, t, current):
        if 0 <= t - when < 950:
            start, y = drag[0]["pixel_xy"]
            finish = drag[-1]["pixel_xy"][0]
            draw.line((20 + start, 82 + y, 20 + finish, 82 + y), fill=AMBER, width=5)
            draw.polygon(
                ((20 + finish, 82 + y), (7 + finish, 73 + y), (7 + finish, 91 + y)),
                fill=AMBER,
            )
        text(1347, 698, "轮廓测量  /  px", 20, DIM)
        for i, (event, label) in enumerate(
            zip(inspected, ["原始", "顶视", "正视", "右视"], strict=True)
        ):
            y = 739 + 37 * i
            seen = t >= event["timestamp_ms"]
            w, h = boxes[event["name"]][2:]
            text(1347, y, label, 19, INK if seen else DIM)
            if seen:
                draw.rounded_rectangle(
                    (1404, y - 7, 1404 + w * 0.62, y + 7),
                    4,
                    ACCENT if w > 100 else "#7398bc",
                )
            text(
                1621,
                y,
                f"{w} × {h}" if seen else "…",
                18,
                ACCENT if seen else DIM,
                "rm",
            )
        if t >= stop:
            text(
                24,
                909,
                f"第二次拉伸    /    已取消 {proof['cancelled_slices']} 片    /    旧计划后续派发 0 次    /    重新观察后只切换视角和工具",
                19,
                ACCENT,
            )
        else:
            text(
                24,
                909,
                "独立桌面实录    /    白圈表示点击，箭头标注拖动路径    /    以转写事件模拟打断",
                19,
                DIM,
            )

    with output_movie(output) as writer:
        render_segment(
            root,
            frames,
            clicks,
            writer,
            face,
            scene="X 轴拉伸、打断和三视图检查",
            platform="Windows 11   ·   Blender 5.2    /    GUI",
            steps=steps,
            decorate=decorate,
            warning=3,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("episode", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, required=True)
    args = parser.parse_args()
    render(args.episode, args.output, args.font)
