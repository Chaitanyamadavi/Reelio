import os
import shutil
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Literal

from .errors import RenderFailed

Mode = Literal["eco", "balanced", "performance"]


@dataclass(frozen=True)
class RenderProfile:
    preview_width: int
    preview_height: int
    threads: int
    motion_workers: int | None
    priority: int


PROFILES: dict[Mode, RenderProfile] = {
    "eco": RenderProfile(640, 360, 1, 1, 10),
    "balanced": RenderProfile(1280, 720, 2, 2, 5),
    "performance": RenderProfile(1920, 1080, 4, None, 0),
}
TEMP_LIMIT = 8 * 1024**3
DISK_RESERVE = 512 * 1024**2


def cache_limit(variable: str, default_mib: int) -> int:
    try:
        mib = int(os.environ.get(variable, default_mib))
    except ValueError:
        mib = default_mib
    return max(0, min(4096, mib)) * 1024**2


class RenderCancelled(RenderFailed):
    pass


@dataclass
class RenderControl:
    mode: Mode
    cancelled: Event
    hardware: bool = False
    progress: Callable[[str, int], None] | None = None

    def check(self, work: Path | None = None) -> None:
        if self.cancelled.is_set():
            raise RenderCancelled("Export cancelled.")
        if work is not None and shutil.disk_usage(work).free < DISK_RESERVE:
            raise RenderFailed("Free at least 512 MiB of disk space to render.")
        if work is not None:
            total = 0
            linked = set()
            for file in work.rglob("*"):
                try:
                    info = file.stat()
                    identity = info.st_dev, info.st_ino
                    if info.st_nlink > 1 and file.is_file():
                        if identity in linked:
                            continue
                        linked.add(identity)
                    total += info.st_size
                except FileNotFoundError:
                    continue  # The renderer replaces progress files atomically.
                if total > TEMP_LIMIT:
                    raise RenderFailed(
                        "The render exceeded the temporary storage limit."
                    )

    def command(self, args: list[str]) -> list[str]:
        priority = PROFILES[self.mode].priority
        nice = shutil.which("nice") if priority else None
        return [nice, "-n", str(priority), *args] if nice else args

    def check_memory(self, *, floor_mib: int | None = None) -> None:
        if floor_mib is None:
            # Eco prepares a single segment or frame batch with one worker.
            floor_mib = 256 if self.mode == "eco" else 384
        if os.name != "posix":
            return
        try:
            with Path("/proc/meminfo").open() as info:
                available = next(
                    (
                        int(line.split()[1])
                        for line in info
                        if line.startswith("MemAvailable:")
                    ),
                    None,
                )
        except OSError:
            return
        if available is not None and available < floor_mib * 1024:
            raise RenderFailed(
                "Available RAM is low. Close other applications and retry."
            )


render_control: ContextVar[RenderControl | None] = ContextVar(
    "render_control", default=None
)
