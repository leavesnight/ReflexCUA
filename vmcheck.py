"""Host-side test runner for an already provisioned VirtualBox guest."""

import argparse
import asyncio
import json
import re
import subprocess
from pathlib import Path
from time import perf_counter_ns

from realtime.clock import Ping, document


def validate_vm(info, port):
    if not 1024 <= port <= 65535:
        raise ValueError("invalid forwarded SSH port")
    if 'VMState="running"' not in info.splitlines():
        raise RuntimeError("VM must be running")
    mappings = re.findall(r'^Forwarding\(\d+\)="([^"]+)"', info, re.MULTILINE)
    if not any(
        re.fullmatch(rf"[^,]+,tcp,127\.0\.0\.1,{port},[^,]*,22", row)
        for row in mappings
    ):
        raise RuntimeError("no loopback-only SSH rule for this VM")


def command(name, port, directory, *, probe=False):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", directory) or name.startswith(
        "-"
    ):
        raise ValueError("expected one project folder under the guest home")
    info = subprocess.run(
        ["VBoxManage", "showvminfo", name, "--machinereadable"],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
        timeout=10,
    )
    validate_vm(info.stdout, port)
    cmd = (
        f'cd "$HOME/{directory}" && test "$(systemd-detect-virt)" = oracle && '
        'export PATH="$PWD/xv/usr/bin:$PATH" REFLEX_NATIVE_TEST=1 && '
        ".venv/bin/python -m "
        + ("realtime.clock" if probe else "unittest discover -s tests/contract")
    )
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=5",
        "-p",
        str(port),
        "127.0.0.1",
        cmd,
    ]


def check(name, port, directory):
    subprocess.run(command(name, port, directory), timeout=120, check=True)


async def calibrate(argv, seconds):
    if not 2 <= seconds <= 120:
        raise ValueError("use 2-120 seconds")
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    samples = []
    try:
        async with asyncio.timeout(seconds + 20):
            for i in range(4 * seconds + 2):
                if i > 1:
                    await asyncio.sleep(0.25)
                send = perf_counter_ns()
                proc.stdin.write(f"{i}\n".encode())
                await proc.stdin.drain()
                row = await proc.stdout.readline()
                end = perf_counter_ns()
                n, arrived, sent = json.loads(row)
                if n != i:
                    raise ValueError("probe order")
                if i:
                    samples.append(Ping(send, arrived, sent, end))
            proc.stdin.close()
            if await proc.wait() != 0:
                raise RuntimeError("clock probe failed")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return document(samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("vm")
    parser.add_argument("--port", type=int, default=2222)
    parser.add_argument("--folder", default="ReflexCUA")
    parser.add_argument(
        "--clock", type=Path, help="Only measure clock offset, writing a new JSON file"
    )
    parser.add_argument("--seconds", type=int, default=10)
    args = parser.parse_args()
    if args.clock:
        argv = command(args.vm, args.port, args.folder, probe=True)
        record = asyncio.run(calibrate(argv, args.seconds))
        with args.clock.open("x", encoding="utf8") as f:
            json.dump(record, f, indent=2)
        print(json.dumps(record["mapping"], indent=2))
    else:
        check(args.vm, args.port, args.folder)
