import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

# Export, transcription and media analysis compete for the same local hardware.
heavy_work = Lock()


def log_job_result(kind, identifier, status, elapsed_s) -> None:
    logging.getLogger("uvicorn.error").info(
        json.dumps(
            {
                "event": "job_finished",
                "job_type": kind,
                "job_id": str(identifier),
                "status": status,
                "elapsed_s": round(elapsed_s, 3),
            },
            separators=(",", ":"),
        )
    )


@dataclass(frozen=True)
class Capacity:
    cpu: int
    ram_mib: int
    gpu_mib: int


def available(gpu=False):
    cpu = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else os.cpu_count() or 1
    )
    ram = 512
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                ram = int(line.split()[1]) // 1024
                break
    except OSError:
        if hasattr(os, "sysconf"):
            try:
                ram = (
                    os.sysconf("SC_AVPHYS_PAGES")
                    * os.sysconf("SC_PAGE_SIZE")
                    // 1024**2
                )
            except (ValueError, OSError):
                pass
    vram = 0
    if gpu:
        try:
            result = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--id=0",
                    "--query-gpu=memory.free",
                    "--format=csv,noheader,nounits",
                ],
                timeout=2,
                text=True,
                stderr=subprocess.DEVNULL,
            )
            vram = int(result.strip())
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return Capacity(cpu, ram, vram)
