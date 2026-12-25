"""Publish one successful debug batch per platform/task. Never rotate captures."""

import platform
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

_TIMED = ContextVar("formal_capture_root", default=None)
SCREEN_TASKS = {
    "quote",
    "gui_only",
    "rename",
    "motion",
    "beacon",
    "blender",
    "blender_color",
    "blender_stretch",
}


def collecting(root):
    batch = _TIMED.get()
    return batch is not None and Path(root).resolve().is_relative_to(batch)


def capture_tags(root):
    return (
        {"capture_profile": "screen/1", "record_video": True}
        if collecting(root)
        else {}
    )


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
        "duplex_quote",
        "duplex_blender_color",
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
        if task not in SCREEN_TASKS:
            yield batch
            return
        token = _TIMED.set(batch.resolve())
        try:
            yield batch
            from recorder.trajectory import publish

            for manifest in sorted(batch.rglob("manifest.json")):
                if not manifest.resolve().is_relative_to(batch.resolve()):
                    raise ValueError("external capture manifest")
                publish(manifest.parent)
        finally:
            _TIMED.reset(token)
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
