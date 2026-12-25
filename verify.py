"""Run only explicitly selected integrations and report any missing coverage."""

import argparse
import contextlib
import json
import os
import platform
import shutil
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from time import monotonic

BASE = Path(__file__).resolve().parent
FLAGS = (
    "REFLEX_BROWSER_TEST",
    "REFLEX_NATIVE_TEST",
    "REFLEX_ASR",
    "REFLEX_BLENDER",
    "REFLEX_AUDIT_TEST",
    "REFLEX_TODO_TEST",
)


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", action="store_true", help="exercise offline Chromium")
    p.add_argument(
        "--todo", action="store_true", help="include the pinned offline TodoMVC surface"
    )
    p.add_argument(
        "--desktop",
        action="store_true",
        help="add Chromium and isolated native desktop tests",
    )
    p.add_argument(
        "--asr",
        type=Path,
        metavar="MODEL",
        help="also run browser, WAV and echo integration tests",
    )
    p.add_argument(
        "--audit",
        action="store_true",
        help="exercise Linux x86-64 isolated quote policy",
    )
    p.add_argument(
        "--blender",
        type=Path,
        metavar="EXE",
        help="exercise an isolated Blender window",
    )
    p.add_argument(
        "--report", type=Path, help="new JSON summary path, never overwritten"
    )
    return p.parse_args(argv)


def configure(args):
    flags = {}
    requested = set()
    if args.report and (args.report.exists() or not args.report.parent.is_dir()):
        raise ValueError("report requires a new file in an existing directory")
    if args.desktop or args.browser or args.asr or args.audit or args.todo:
        flags["REFLEX_BROWSER_TEST"] = "1"
        requested.update(
            (
                "test_action_dsl",
                "test_barge_in",
                "test_collect",
                "test_dataset",
                "test_rename",
                "test_review",
                "test_stdio",
                "test_trajectory",
            )
        )
    if args.desktop:
        flags["REFLEX_NATIVE_TEST"] = "1"
        requested.add("test_beacon")
    if args.todo:
        from tasks.todo.app import CACHE, DIGESTS, checked

        for name in DIGESTS:
            if not (CACHE / name).is_file():
                raise ValueError("run python -m tasks.todo.app to prepare TodoMVC")
            checked(name, (CACHE / name).read_bytes())
        flags["REFLEX_TODO_TEST"] = "1"
        requested.add("test_todo_surface")
    if args.desktop or args.blender:
        if sys.platform not in ("win32", "linux"):
            raise ValueError("native tests require Windows or Linux")
        if sys.platform == "linux" and not all(
            shutil.which(n) for n in ("Xvfb", "xauth")
        ):
            raise ValueError("native tests require Xvfb and xauth")
    if args.asr:
        if not (find_spec("sherpa_onnx") and find_spec("pywebrtc_audio")):
            raise ValueError("run uv with --extra speech --extra echo")
        if not all(
            (args.asr / name).is_file()
            for name in (
                "model.int8.onnx",
                "tokens.txt",
                "test_wavs/0.wav",
                "test_wavs/1.wav",
            )
        ):
            raise ValueError("model and test WAVs required")
        flags["REFLEX_ASR"] = str(args.asr.resolve())
        requested.update(("test_echo", "test_voice"))
    if args.blender:
        if not args.blender.is_file():
            raise ValueError("missing Blender executable")
        flags["REFLEX_BLENDER"] = str(args.blender.resolve())
        requested.update(
            ("test_stretch",)
            if sys.platform == "win32"
            else ("test_material", "test_blender")
        )
    if args.audit:
        if sys.platform != "linux" or platform.machine() != "x86_64":
            raise ValueError("--audit requires Linux x86-64")
        if not all(Path("/usr/bin", s).is_file() for s in ("gcc", "bwrap", "strace")):
            raise ValueError("missing gcc, bwrap or strace")
        flags["REFLEX_AUDIT_TEST"] = "1"
        requested.add("test_audit")
    return flags, requested


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = []

    def addSuccess(self, test):
        self.passed.append(test.id())
        super().addSuccess(test)


def summary(result, requested, elapsed):
    def module(name):
        return name.split(".")[0]

    skipped = [t.id() for t, _ in result.skipped]
    missing = requested - {module(s) for s in result.passed}
    missing.update(module(s) for s in skipped if module(s) in requested)
    return {
        "ok": bool(result.wasSuccessful() and result.testsRun and not missing),
        "platform": platform.system(),
        "python": platform.python_version(),
        "seconds": round(elapsed, 2),
        "total": result.testsRun,
        "passed": len(result.passed),
        "skipped": skipped,
        "failed": [t.id() for t, _ in result.failures + result.errors],
        "requested_suites": sorted(requested),
        "missing_suites": sorted(missing),
    }


def main(argv=None):
    args = parse(argv)
    try:
        flags, requested = configure(args)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    for name in FLAGS:
        os.environ.pop(name, None)
    os.environ.update(flags)
    started = monotonic()
    with contextlib.redirect_stdout(sys.stderr):
        suite = unittest.TestLoader().discover(str(BASE / "tests" / "contract"))
        result = unittest.TextTestRunner(resultclass=Result).run(suite)
    output = summary(result, requested, monotonic() - started)
    text = json.dumps(output, indent=2)
    if args.report:
        with args.report.open("x", encoding="utf8") as f:
            f.write(text + "\n")
    print(text)
    return 0 if output["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
