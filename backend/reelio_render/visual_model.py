"""Explicitly provision Reelio's pinned local person-segmentation model."""

import argparse
from hashlib import sha256
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from .segmentation import MODEL_BYTES, MODEL_SHA256, MODEL_URL, model_file


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-download",
        action="store_true",
        help="download the 250,177-byte Apache-2.0 Google MediaPipe model",
    )
    args = parser.parse_args()
    target = model_file()
    if target.is_file() and target.stat().st_size == MODEL_BYTES:
        if sha256(target.read_bytes()).hexdigest() == MODEL_SHA256:
            print(f"Verified local model at {target}")
            return
    if not args.allow_download:
        parser.error(
            "Download requires --allow-download. The 250,177-byte model uses "
            "256 × 144 CPU inference with one worker and the optional visual runtime."
        )
    with urlopen(MODEL_URL, timeout=30) as response:
        data = response.read(MODEL_BYTES + 1)
    if len(data) != MODEL_BYTES or sha256(data).hexdigest() != MODEL_SHA256:
        parser.error("The downloaded model did not match its pinned size and SHA-256.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as staged:
        from pathlib import Path

        temporary = Path(staged.name)
        staged.write(data)
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Verified and installed {MODEL_BYTES} bytes at {target}")


if __name__ == "__main__":
    main()
