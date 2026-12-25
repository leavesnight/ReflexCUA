"""Build one offline HTML viewer for verified recordings. No server or network."""

import argparse
import base64
import hashlib
import json
import struct
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from recorder.duplex_media import read_pcm
from recorder.evidence import asset, load, require
from recorder.trajectory import FILES, verify


def uri(data, kind):
    return "data:" + kind + ";base64," + base64.b64encode(data).decode("ascii")


def peaks(root, timeline):
    out = {}
    for role, name in timeline.get("tracks", {}).items():
        data = read_pcm(asset(root, name), timeline["audio_samples"])
        stride = max(1, len(data) // 2400) * 2
        out[role] = [
            max(abs(v) for (v,) in struct.iter_unpack("<h", data[i : i + stride]))
            for i in range(0, len(data), stride)
        ]
    return out


def collect(paths):
    images = {}
    samples = []
    seen = set()
    for root in paths:
        item = verify(root)
        require(
            item["capture"]["profile"] in ("duplex/1", "screen/1")
            and item["trajectory_id"] not in seen,
            "requires unique, timed recordings",
        )
        seen.add(item["trajectory_id"])
        t = load(root, "timeline.json")
        frames = {}
        for step in item["steps"]:
            for key in ("obs_screenshot", "post_screenshot"):
                name = step[key]
                if name not in frames:
                    data = asset(root, name).read_bytes()
                    digest = hashlib.sha256(data).hexdigest()
                    frames[name] = digest
                    if digest not in images:
                        images[digest] = uri(data, "image/png")
        samples.append(
            {
                "item": item,
                "video": uri(asset(root, "screen.mp4").read_bytes(), "video/mp4"),
                "frames": frames,
                "timeline": t,
                "peaks": peaks(root, t),
                "outcome": load(root, "verdict.json"),
            }
        )
    return {"images": images, "samples": samples}


def bundle(paths, output):
    """Allowlisted original evidence only. Do not include voices from unrelated tasks."""
    with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        for i, root in enumerate(paths, 1):
            item = verify(root)
            mode = item["capture"]["profile"]
            require(mode in ("duplex/1", "screen/1"), "unexpected capture mode")
            names = {
                "trajectory.json",
                "manifest.json",
                "clock.json",
                "events.jsonl",
                "verdict.json",
                "timeline.json",
                "screen.mp4",
            }
            if (root / "step_review.json").exists():
                names.add("step_review.json")
            if mode == "duplex/1":
                names.update(
                    name
                    for name in FILES
                    if name.endswith(".wav") or name == "audio.json"
                )
            if item["capture"]["task"] == "quote":
                names.add("artifacts/quote.csv")
            if item["capture"]["task"] == "todo":
                names.add("receipts.json")
            if item["capture"]["task"] == "motion":
                names.update({"motion.jsonl", "pointer-windows.jsonl", "chunks.jsonl"})
            if item["capture"]["task"] == "beacon":
                names.add("receipt.json")
            if (
                item["capture"]["task"] == "rename"
                and (root / "artifacts/receipt.json").exists()
            ):
                names.add("artifacts/receipt.json")
            for line in asset(root, "events.jsonl").read_text("utf8").splitlines():
                row = json.loads(line)
                if row["type"] == "frame":
                    names.add(row["path"])
            for name in sorted(names):
                archive.write(asset(root, name), f"{i:02}/{name}")


def render(paths, output):
    data = collect(paths)
    template = Path(__file__).with_name("playback.html").read_text("utf8")
    payload = json.dumps(
        data, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).replace("<", r"\u003c")
    with output.open("x", encoding="utf8") as f:
        f.write(template.replace("___CAPTURES___", payload))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("episodes", nargs="+", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument(
        "--archive",
        type=Path,
        help="Additionally package the raw recordings, including any supplied correction",
    )
    args = p.parse_args()
    render(args.episodes, args.output)
    if args.archive:
        bundle(args.episodes, args.archive)
    print(args.output)
