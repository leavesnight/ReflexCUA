"""Host-side test runner for an already provisioned VirtualBox guest."""

import argparse
import re
import subprocess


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


def check(name, port, directory):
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
        ".venv/bin/python -m unittest discover -s tests/contract"
    )
    subprocess.run(
        [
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
        ],
        timeout=120,
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("vm")
    parser.add_argument("--port", type=int, default=2222)
    parser.add_argument("--folder", default="ReflexCUA")
    args = parser.parse_args()
    check(args.vm, args.port, args.folder)
