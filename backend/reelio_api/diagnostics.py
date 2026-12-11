import os
import platform
import shutil
from importlib.metadata import PackageNotFoundError, version

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from reelio_core.resources import heavy_work
from reelio_render.control import PROFILES
from reelio_render.segmentation import model_available

from .projects import Store

router = APIRouter(prefix="/api", tags=["diagnostics"])


def _available_space(path):
    try:
        return shutil.disk_usage(path).free // (1024 * 1024)
    except OSError:
        return None


def _memory_mib():
    try:
        with open("/proc/meminfo", encoding="ascii") as info:
            for line in info:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


@router.get("/diagnostics")
def diagnostics(projects: Store, download: bool = False):
    packages = {}
    for name in (
        "fastapi",
        "mcp",
        "playwright",
        "faster-whisper",
        "opencv-python-headless",
        "ai-edge-litert",
    ):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    result = {
        "schema_version": 1,
        "os": platform.system(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
        "available_memory_mib": _memory_mib(),
        "available_disk_mib": _available_space(projects.root),
        "media_worker_busy": heavy_work.locked(),
        "executables": {
            "ffmpeg": shutil.which(os.getenv("REELIO_FFMPEG", "ffmpeg")) is not None,
            "ffprobe": shutil.which(projects.ffprobe) is not None,
            "node": shutil.which(os.getenv("REELIO_NODE", "node")) is not None,
        },
        "packages": packages,
        "person_model_ready": model_available(),
        "profiles": {
            mode: {
                "ffmpeg_threads": profile.threads,
                "motion_workers": profile.motion_workers,
            }
            for mode, profile in PROFILES.items()
        },
    }
    headers = {"Cache-Control": "no-store"}
    if download:
        headers["Content-Disposition"] = (
            'attachment; filename="reelio-diagnostics.json"'
        )
    return JSONResponse(result, headers=headers)
