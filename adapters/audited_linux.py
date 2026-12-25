"""One-shot, isolated policy for the approved Linux x86-64 quote fixture.

The supervisor launches only the bundled policy. No caller-selected binary,
command, trace target, browser path, or general-purpose tool is exposed to it.
"""

import platform
import re
import subprocess
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from inference.action_dsl import Decoder
from recorder.evidence import require

BASE = Path(__file__).resolve().parents[1]
SOURCE = "policies/quote_actor.c"
PROFILE = "quote-linux-x86_64/1"
OBS_BYTES = 2 + 240 * 160 * 3


def policy_hash():
    digest = sha256(PROFILE.encode())
    for name in (
        SOURCE,
        "adapters/audited_linux.py",
        "adapters/browser.py",
        "adapters/base.py",
        "core/action_chunk.py",
        "core/episode.py",
        "core/executor.py",
        "core/session.py",
        "inference/action_dsl.py",
        "recorder/audit.py",
        "recorder/batches.py",
        "recorder/dataset.py",
        "recorder/duplex_media.py",
        "recorder/evidence.py",
        "recorder/trajectory.py",
        "strict_quote.py",
        "tasks/quote/index.html",
        "tasks/quote/verify.py",
    ):
        digest.update(name.encode() + b"\0")
        digest.update(
            sha256((BASE / name).read_bytes().replace(b"\r\n", b"\n")).digest()
        )
    return digest.hexdigest()


def parse_trace(text, expected_bytes, output_bytes):
    lines = text.splitlines()
    active = [
        i
        for i, line in enumerate(lines)
        if line.startswith("prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER,")
        and line.endswith("= 0")
    ]
    require(len(active) == 1, "missing filter activation")
    start = active[0]
    require(
        start > 0
        and re.fullmatch(
            r"prctl\(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0\)\s+= 0", lines[start - 1]
        ),
        "missing no_new_privs",
    )
    phase = lines[start + 1 :]
    require(
        len(phase) >= 4
        and phase[-1] == "+++ exited with 0 +++"
        and re.fullmatch(r"exit_group\(0\)\s+= \?", phase[-2]),
        "policy did not exit cleanly",
    )
    # Whitelist ALL calls after confinement. Partial, unexpected or failed calls reject.
    read = 0
    for line in phase[:-3]:
        match = re.fullmatch(r"read\(0, .+, (\d+)\)\s+= (\d+)", line)
        require(
            match and int(match[1]) == expected_bytes - read and int(match[2]) > 0,
            "unexpected policy syscall",
        )
        read += int(match[2])
    match = re.fullmatch(r"write\(1, .+, (\d+)\)\s+= (\d+)", phase[-3])
    require(
        read == expected_bytes
        and match
        and int(match[1]) == int(match[2]) == output_bytes,
        "incomplete pipe audit",
    )
    return {
        "stdin_bytes": read,
        "stdout_bytes": output_bytes,
        "reads": len(phase) - 3,
        "writes": 1,
        "exit": 0,
        "process": 0,
        "file": 0,
        "network": 0,
    }


def packet(frame, accepted, changed):
    with Image.open(frame) as image:
        require(
            image.format == "PNG" and image.size == (960, 640), "unexpected observation"
        )
        pixels = (
            image.convert("RGB").resize((240, 160), Image.Resampling.NEAREST).tobytes()
        )
    return bytes((accepted, changed)) + pixels


def expected(case):
    plan = ["C 625 357", 'T "90"', "C 625 482", 'T "180"']
    if case == "change":
        plan += ["C 625 357", "K select_all", 'T "85"']
    else:
        require(case == "normal", "unsupported goal")
    return plan + ["C 500 655"]


class QuoteActor:
    def __init__(self, path):
        self.exe = path
        self.binary = sha256(path.read_bytes()).hexdigest()

    def invoke(self, data, *, probe=None):
        require(
            len(data) == OBS_BYTES
            and sha256(self.exe.read_bytes()).hexdigest() == self.binary,
            "unapproved policy or input",
        )
        with TemporaryDirectory(dir=self.exe.parent) as tmp:
            trace = Path(tmp) / "trace"
            cmd = [
                "/usr/bin/strace",
                "-ff",
                "-q",
                "-s",
                "16",
                "-o",
                str(trace),
                "/usr/bin/bwrap",
                "--unshare-all",
                "--new-session",
                "--die-with-parent",
                "--hostname",
                "reflex",
                "--cap-drop",
                "ALL",
                "--ro-bind",
                str(self.exe),
                "/agent",
                "--remount-ro",
                "/",
                "--",
                "/agent",
            ]
            result = subprocess.run(
                cmd,
                cwd=tmp,
                env={},
                input=data,
                capture_output=True,
                timeout=5,
                check=False,
            )
            traces = []
            for path in Path(tmp).glob("trace.*"):
                raw = path.read_text("utf8")
                if 'execve("/agent", ["/agent"],' in raw:
                    traces.append(raw)
            require(len(traces) == 1, "expected one traced worker")
            text = traces[0]
            if probe is not None:
                after = text.split("prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER,")[-1]
                require(
                    result.returncode != 0
                    and not result.stdout
                    and "killed by SIGSYS" in after
                    and "\n" + probe + "(" in after,
                    "negative control was not blocked",
                )
                return probe
            require(
                result.returncode == 0 and not result.stderr,
                "policy abstained or sandbox unavailable",
            )
            counts = parse_trace(text, OBS_BYTES, len(result.stdout))
            return result.stdout, counts

    def preflight(self):
        return [
            self.invoke(bytes((0, i)) + bytes(OBS_BYTES - 2), probe=call)
            for i, call in enumerate(("execve", "access", "socket"), 250)
        ]

    def decide(self, frame, case, accepted):
        data = packet(frame, accepted, int(case == "change" and accepted >= 4))
        raw, calls = self.invoke(data)
        decoder = Decoder(max_lines=1)
        ((_, action),) = decoder.feed(raw)
        decoder.finish()
        # The policy cannot use a successful earlier click as authority to save.
        require(
            raw == (expected(case)[accepted] + "\n").encode(),
            "proposal outside approved transition",
        )
        return action, {
            "binary_sha256": self.binary,
            "input_sha256": sha256(data).hexdigest(),
            "command": raw.decode("ascii").strip(),
            "audit": calls,
        }


@contextmanager
def compiled_actor():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("the audited policy requires Linux x86-64")
    with TemporaryDirectory() as tmp:
        path = Path(tmp).resolve() / "quote"
        subprocess.run(
            [
                "/usr/bin/gcc",
                "-O2",
                "-static",
                "-Wall",
                "-Werror",
                "-o",
                str(path),
                str(BASE / SOURCE),
            ],
            check=True,
            env={"PATH": "/usr/bin:/bin", "TMPDIR": tmp},
            cwd=tmp,
            timeout=30,
        )
        yield QuoteActor(path)
