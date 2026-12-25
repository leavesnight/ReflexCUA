"""Publish one successful debug batch per platform/task. Never rotate captures."""

import platform
import shutil
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4


@contextmanager
def batch_dir(base: Path, task: str, collect: bool = False, *, output=None):
    if task not in (
        "quote",
        "gui_only",
        "motion",
        "beacon",
        "bridge",
        "rename",
        "blender",
        "blender_color",
        "blender_stretch",
        "voice",
        "demonstrations",
        "todo_terminal",
        "todo_local",
        "todo_review",
        "todo_pipe",
    ):
        raise ValueError("Unknown task")
    system = platform.system().lower()
    parent = base / "runs" / ("macos" if system == "darwin" else system) / task
    parent.mkdir(parents=True, exist_ok=True)
    if collect:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        batch = parent / f"capture-{stamp}-{uuid4().hex[:10]}"
        batch.mkdir()
        print(batch, flush=True, file=output)
        yield batch
        return

    latest = parent / "latest"
    with TemporaryDirectory(dir=parent, prefix=".debug-") as temp:
        stage = Path(temp) / "batch"
        stage.mkdir()
        yield stage
        marker = ".reflexcua-debug"
        (stage / marker).write_text(task, encoding="utf8")
        old = parent / f".previous-{uuid4().hex}"
        if latest.exists():
            if (
                latest.resolve() != parent.resolve() / "latest"
                or not (latest / marker).is_file()
                or (latest / marker).read_text(encoding="utf8") != task
            ):
                raise FileExistsError(
                    f"Refusing to rotate unmanaged directory: {latest}"
                )
            latest.rename(old)
        try:
            stage.rename(latest)
        except OSError:
            if old.exists() and not latest.exists():
                old.rename(latest)
            raise
        if old.exists():
            shutil.rmtree(old)
        print(latest, flush=True, file=output)
