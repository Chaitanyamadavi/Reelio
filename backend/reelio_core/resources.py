import json
import logging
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
