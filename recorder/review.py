"""Create a self-contained offline review. Only selected episode PNGs are embedded."""

import argparse
import base64
import json
from hashlib import sha256
from pathlib import Path

from recorder.audit import validate_audit
from recorder.chunk_export import chunks
from recorder.dataset import approved, discover
from recorder.evidence import asset, read_episode, require

NAMES = {
    "blender": "Blender",
    "blender_color": "Blender 材质",
    "blender_stretch": "Blender 造型",
    "rename": "稿件改名",
    "quote": "报价单",
    "motion": "连续拖拽",
    "beacon": "信号游戏",
}
CASES = {
    "voice": "语音制动测试",
    "orbit": "转动与恢复视角",
    "before": "点红色前改口",
    "stretch": "拉伸打断与三视图",
    "after": "点红色后改口",
    "recover": "回退后接管",
    "shortcut": "快捷键生效",
    "direct": "第二入口生效",
    "missing": "找不到入口",
    "locked": "面板无法关闭",
    "stop": "回退时停止",
    "wait-stop": "等待中喊停",
    "timeout": "界面确认超时",
    "normal": "首次提交",
    "change": "提交前改口",
    "wrong": "错误报价",
    "full": "完整动作",
    "replay": "回放",
}
OPS = {
    "type": "输入",
    "hotkey": "按键",
    "click": "点击",
    "move": "移动",
    "down": "按下",
    "up": "松开",
    "keydown": "键盘按下",
    "keyup": "键盘松开",
    "wait": "等待",
}


def describe(event, task=None):
    if event["op"] in ("move", "click") and task in (
        "blender_stretch",
        "blender_color",
    ):
        from tasks.blender import material as colors
        from tasks.blender import stretch as shape

        names = {
            shape.DISMISS: "关闭欢迎页",
            shape.TOP: "切换顶视图",
            shape.SCALE: "选择缩放工具",
            shape.SELECT: "退出缩放工具",
            shape.FRONT: "切换正视图",
            shape.SIDE: "切换右视图",
            colors.TAB: "材质属性",
            colors.PREVIEW: "材质预览",
            colors.SWATCH: "基础色",
            colors.RED: "红色色盘位置",
            colors.BLUE: "蓝色色盘位置",
            colors.AWAY: "收起色盘",
            colors.CENTER: "聚焦视口",
        }
        label = names.get(tuple(event["pixel_xy"]))
        if label:
            if (
                task == "blender_color"
                and event["op"] == "move"
                and label not in ("收起色盘", "聚焦视口")
            ):
                return "移到" + label
            return label
    value = event["value"]
    if isinstance(value, list):
        value = f"({value[0]:.0f}, {value[1]:.0f})"
    return (OPS[event["op"]] + " " + str(value or "")).strip()


def episode(root, images):
    meta, rows, verdict = read_episode(root)
    if meta.get("mode") == "gui_only":
        validate_audit(root, meta, rows)
    blocks = list(chunks(rows))
    good = approved(root, meta, rows, verdict, blocks)
    task = meta["task"]
    case = meta.get("case", "")
    name = (
        NAMES[task]
        + " · "
        + (CASES.get(case, case) if case else "第 " + str(meta["seed"]) + " 号布局")
    )
    frames = {r["frame_id"]: r for r in rows if r["type"] == "frame"}

    def include(fid):
        raw = asset(root, frames[fid]["path"]).read_bytes()
        key = sha256(raw).hexdigest()
        if key not in images:
            images[key] = base64.b64encode(raw).decode("ascii")
        return key

    steps = []
    level = None
    labels = {b["chunk_id"]: b for b in blocks}
    by_id = {}
    current = None
    last_frame = 1
    last_pointer = None
    for r in rows:
        k = r["type"]
        if k == "frame":
            last_frame = r["frame_id"]
        elif k == "projection" and current:
            current["after"] = include(r["frame_id"])
            view = {
                "initial": "拉伸前",
                "stretched": "俯视图",
                "front": "正视图",
                "side": "右视图",
            }[r["name"]]
            current["note"] = f"{view} · {r['box'][2]} × {r['box'][3]} px"
        elif k == "material_check" and current:
            if r["name"] != "resumed":
                current["after"] = include(r["frame_id"])
                current["note"] = {
                    "ready": "已进入材质预览",
                    "requested": "红色已生效" if case == "after" else "未点红色",
                    "finished": "最终颜色已确认，材质和立方体都为蓝色",
                }[r["name"]]
        elif k == "checkpoint" and current:
            current["after"] = include(r["frame_id"])
            current["note"] = {
                "front": "已确认正视图",
                "orbit": "视角已改变，中键释放",
                "restored": "已恢复正视图",
                "scaled": "立方体放大至两倍",
                "undone": "撤销后与基线一致",
            }[r["name"]]
        elif k in ("decision", "attempt"):
            level = r["level"]
        elif k == "handback":
            level = 1
        elif k == "interrupt":
            steps.append(
                {
                    "title": "停止派发",
                    "note": "计划失效，等待释放输入",
                    "time": r["timestamp_ms"],
                    "plan": r["plan_id"],
                    "before": include(last_frame),
                    "after": include(last_frame),
                    "status": "pause",
                    "level": "控制",
                    "mask": [],
                }
            )
        elif k == "stopped":
            stop = next(s for s in reversed(steps) if s["status"] == "pause")
            stop["note"] = (
                f"已停止 · {r['stopped_ms'] - r['received_ms']:.2f} ms · 旧计划失效"
            )
        elif k == "prediction" and r["chunk_id"] in labels:
            b = labels[r["chunk_id"]]
            events = b["events"]
            title = (
                describe(events[0], task)
                if len(events) == 1
                else f"连续动作 · 已执行 {sum(b['mask'])}/{len(b['mask'])} 片"
            )
            if not events:
                title = {
                    "blender_color": "取消红色点击",
                    "blender_stretch": "取消第二次拉伸",
                }.get(task, "取消等待")
            keep = r["chunk_id"] in good
            p = b["purpose"]
            status = "keep" if keep else "omit"
            note = "回执与验收通过" if keep else "未进入正向样本"
            if task in ("blender_stretch", "blender_color") and events:
                status = "check"
                note = (
                    "检查形状与控制权，只用于验证"
                    if task == "blender_stretch"
                    else "目标中途变更，只用于验证"
                )
                if task == "blender_stretch" and len(events) > 1:
                    title = "沿 X 轴拉伸一次"
                    note = "连续派发拖动路径，结果由三视图复核"
            if p == "rollback":
                note = "撤销本次操作"
            path = []
            for event in events:
                if event["op"] == "down" and last_pointer is not None and not path:
                    path.append(last_pointer)
                if event["op"] in ("click", "move"):
                    last_pointer = event["value"]
                    if event["op"] == "move":
                        path.append(last_pointer)
            current = {
                "title": title,
                "time": r["timestamp_ms"],
                "level": "回退"
                if p == "rollback"
                else (f"L{level}" if level else "执行"),
                "plan": r["plan_id"],
                "before": include(r["frame_id"]),
                "after": include(b["post_frame_id"] or r["frame_id"]),
                "mask": b["mask"],
                "status": status,
                "note": note,
                "point": next((e["value"] for e in events if e["op"] == "click"), None),
                "path": path if len(path) >= 2 else [],
            }
            steps.append(current)
            by_id[b["chunk_id"]] = current
        elif k == "outcome" and current:
            current["note"] = {
                "confirmed_no_effect": "已确认无效，换层尝试",
                "needs_recovery": "误开面板，需要回退",
                "success": "焦点已确认" if task == "rename" else "命中目标",
                "unknown": "结果待核对",
            }[r["result"]]
        elif k == "rollback" and current:
            current["note"] = (
                "已核对恢复画面" if r["verified"] else "恢复失败，禁止继续写入"
            )
        elif k == "save_state" and current:
            current["note"] = (
                "界面确认超时，已查回执"
                if r["state"] != "saved"
                else "保存成功，已查回执"
            )
    for b in blocks:
        if b["stop_reason"] == "interrupt":
            next_frame = next((f for f in frames if f > b["frame_id"]), None)
            if next_frame:
                by_id[b["chunk_id"]]["after"] = include(next_frame)
    require(steps, "empty episode")
    return {
        "name": name,
        "mode": "独立审计" if meta.get("mode") == "gui_only" else "联调样本",
        "steps": steps,
        "platform": meta["platform"],
        "accepted": len(good),
        "passed": verdict["passed"],
        "success": verdict.get("task_success", verdict["passed"]),
        "commits": verdict.get("commits"),
        "preplan": verdict.get("reused", False),
    }


def render(paths, output):
    images = {}
    entries = [episode(root, images) for root in discover(paths)]
    data = json.dumps(
        {"items": entries, "images": images}, ensure_ascii=True, separators=(",", ":")
    ).replace("<", "\\u003c")
    template = Path(__file__).with_name("review.html").read_text("utf8")
    with Path(output).open("x", encoding="utf8") as f:
        f.write(template.replace("__PAYLOAD__", data))
    return len(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(render(args.paths, args.output), "episodes")
