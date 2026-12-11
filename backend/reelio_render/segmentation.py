import importlib.util
import os
import struct
import zlib
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from reelio_core.models import MediaAsset
from reelio_core.visual_models import VisualMask

from .control import Mode, cache_limit, render_control
from .errors import RenderFailed
from .visual_analysis import decode_frames

MODEL_BYTES = 250_177
MODEL_SHA256 = "490e9ea734313e0de10fa0cd9e3c6133e36ea4db2b7a49bde9ef019f72796b8e"
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/image_segmenter/"
    "selfie_segmenter_landscape/float16/1/selfie_segmenter_landscape.tflite"
)
MAX_MASK_SAMPLES = 480
EDGES = {"eco": 256, "balanced": 384, "performance": 512}


def model_file() -> Path:
    return Path(
        os.getenv(
            "REELIO_SEGMENTATION_MODEL",
            str(
                Path(__file__).resolve().parents[2]
                / "data/models/selfie_segmenter_landscape.tflite"
            ),
        )
    )


def model_available() -> bool:
    model = model_file()
    return (
        model.is_file()
        and model.stat().st_size == MODEL_BYTES
        and sha256(model.read_bytes()).hexdigest() == MODEL_SHA256
        and importlib.util.find_spec("ai_edge_litert") is not None
    )


@dataclass(frozen=True)
class MaskSamples:
    path: Path
    width: int
    height: int
    interval_us: int
    frames: int
    cached: bool = False
    misses: int = 0


def prepare_mask(
    mask: VisualMask,
    asset: MediaAsset,
    source: Path,
    work: Path,
    cache: Path | None,
    start_us: int,
    end_us: int,
    mode: Mode,
    ffmpeg: str,
    report=lambda *_: None,
) -> MaskSamples:
    from reelio_core.camera_models import Region

    dimensions = asset.resolution
    if dimensions is None:
        raise RenderFailed("Masking requires known video dimensions.")
    control = render_control.get()
    if control:
        control.check(work)
    edge = EDGES[mode]
    scale = min(1, edge / max(dimensions.width, dimensions.height))
    width, height = (
        max(2, round(dimensions.width * scale)),
        max(2, round(dimensions.height * scale)),
    )
    interval = mask.segmentation.interval_us
    step = interval if mask.kind == "person" else end_us - start_us
    count = (end_us - start_us + step - 1) // step
    if count > MAX_MASK_SAMPLES:
        raise RenderFailed(
            "Person segmentation allows 480 samples. Trim the clip or increase the interval."
        )
    if mask.kind == "person" and not model_available():
        raise RenderFailed(
            "Install the optional visual runtime and explicitly provision the MediaPipe model."
        )
    stat = source.stat()
    geometry = Region() if mask.kind == "person" else mask.region
    key = sha256(
        str(
            (
                str(source),
                stat.st_mtime_ns,
                stat.st_size,
                mask.kind,
                geometry.model_dump_json(),
                mask.feather,
                mask.expansion,
                mask.invert,
                mask.segmentation.model_dump_json(),
                start_us,
                end_us,
                width,
                height,
                MODEL_SHA256,
                2,
            )
        ).encode()
    ).hexdigest()
    expected = width * height * count
    budget = cache_limit("REELIO_MASK_CACHE_MIB", 256)
    if cache is not None and expected > budget:
        cache = None
    if cache is not None:
        cache.mkdir(exist_ok=True)
    destination = (cache or work) / f"mask-{key}.gray"
    meta = destination.with_suffix(".misses")
    if (
        destination.is_file()
        and not destination.is_symlink()
        and destination.stat().st_size == expected
    ):
        try:
            misses = (
                int(meta.read_text()) if meta.is_file() and not meta.is_symlink() else 0
            )
        except (ValueError, OSError):
            misses = -1
        if 0 <= misses <= count:
            return MaskSamples(destination, width, height, step, count, True, misses)

    try:
        import numpy as np
    except ImportError as error:
        raise RenderFailed(
            "Install the optional visual or camera extra to use masks."
        ) from error

    with TemporaryDirectory(prefix="visual-mask-", dir=destination.parent) as temporary:
        scratch = Path(temporary)
        matte = scratch / "mask.gray"
        misses = 0
        if mask.kind == "person":
            if control:
                control.check(scratch)
                control.check_memory()
            deadline = monotonic() + 180
            rgb = scratch / "source.rgb"
            scale = min(256 / dimensions.width, 144 / dimensions.height)
            content_width = max(2, min(256, round(dimensions.width * scale / 2) * 2))
            content_height = max(2, min(144, round(dimensions.height * scale / 2) * 2))
            left, top = (256 - content_width) // 2, (144 - content_height) // 2
            decode_frames(
                source,
                rgb,
                256,
                144,
                f"1000000/{step}",
                start_us,
                count,
                deadline,
                ffmpeg,
                content=(content_width, content_height),
            )
            inference = _person_inference()
            previous = None
            lost = 0
            with rgb.open("rb") as frames, matte.open("xb") as output:
                for index in range(count):
                    if control:
                        control.check()
                    if monotonic() > deadline:
                        raise RenderFailed("Person mask generation timed out.")
                    frame = frames.read(256 * 144 * 3)
                    confidence = (
                        inference(frame) if len(frame) == 256 * 144 * 3 else None
                    )
                    if confidence is not None:
                        confidence = confidence[
                            top : top + content_height, left : left + content_width
                        ]
                    if (
                        confidence is None
                        or np.count_nonzero(confidence > mask.segmentation.confidence)
                        < 120
                    ):
                        lost += 1
                        misses += 1
                        if previous is not None and lost <= 2:
                            alpha = previous
                        elif mask.segmentation.fallback == "original":
                            output.write(bytes([255]) * width * height)
                            previous = None
                            continue
                        else:
                            raise RenderFailed(
                                "Person confidence was too low. Select a manual mask or an original-picture fallback."
                            )
                    else:
                        lost = 0
                        alpha = np.clip(
                            (confidence - mask.segmentation.confidence) / 0.18 + 0.5,
                            0,
                            1,
                        )
                        alpha = _resample(alpha, width, height)
                        if previous is not None:
                            smooth = min(0.92, mask.segmentation.smoothing)
                            alpha = alpha * (1 - smooth) + previous * smooth
                        previous = alpha
                    output.write(_mask_bytes(alpha, mask))
                    report("Segmenting subject", round(100 * (index + 1) / count))
        else:
            ys, xs = np.mgrid[:height, :width]
            cx = geometry.x + geometry.width / 2
            cy = geometry.y + geometry.height / 2
            dx = abs((xs + 0.5) / width - cx)
            dy = abs((ys + 0.5) / height - cy)
            rx, ry = geometry.width / 2, geometry.height / 2
            if mask.kind == "rectangle":
                distance = np.minimum(rx - dx, ry - dy)
            else:
                distance = (1 - np.sqrt((dx / rx) ** 2 + (dy / ry) ** 2)) * min(rx, ry)
            distance = distance + mask.expansion
            alpha = (
                np.clip(distance / mask.feather + 0.5, 0, 1)
                if mask.feather
                else (distance >= 0)
            )
            matte.write_bytes(_mask_bytes(alpha, mask, geometry=True))
        if control:
            control.check(scratch)
        if destination.is_symlink():
            raise RenderFailed("The mask cache location is invalid.")
        if cache is not None:
            record = scratch / "misses"
            record.write_text(str(misses))
            record.replace(meta)
        matte.replace(destination)
        if cache is not None:
            _trim_cache(cache, destination, budget)
    return MaskSamples(destination, width, height, step, count, False, misses)


def _resample(alpha, width, height):
    import numpy as np

    if alpha.shape == (height, width):
        return alpha
    rows = np.linspace(0, alpha.shape[0] - 1, height)
    columns = np.linspace(0, alpha.shape[1] - 1, width)
    x0, y0 = columns.astype(int), rows.astype(int)
    x1 = np.minimum(x0 + 1, alpha.shape[1] - 1)
    y1 = np.minimum(y0 + 1, alpha.shape[0] - 1)
    horizontal = alpha[:, x0] * (1 - (columns - x0)) + alpha[:, x1] * (columns - x0)
    return (
        horizontal[y0] * (1 - (rows - y0)[:, None])
        + horizontal[y1] * (rows - y0)[:, None]
    )


def _mask_bytes(alpha, mask: VisualMask, *, geometry: bool = False) -> bytes:
    import numpy as np

    if not geometry and (mask.expansion or mask.feather):
        # Shift neighborhoods in a separable rectangular structuring element.
        radius = min(24, round(abs(mask.expansion) * min(alpha.shape)))
        if radius:
            reducer = np.maximum if mask.expansion > 0 else np.minimum
            for axis in (0, 1):
                padding = [
                    (radius, radius) if item == axis else (0, 0) for item in (0, 1)
                ]
                padded = np.pad(alpha, padding, mode="edge")
                for orientation in range(2 * radius + 1):
                    values = (
                        padded[orientation : orientation + alpha.shape[0], :]
                        if axis == 0
                        else padded[:, orientation : orientation + alpha.shape[1]]
                    )
                    alpha = (
                        values.copy() if orientation == 0 else reducer(alpha, values)
                    )
        spread = min(16, round(mask.feather * min(alpha.shape)))
        if spread:
            for axis in (0, 1):
                alpha = np.apply_along_axis(
                    lambda line: np.convolve(
                        np.pad(line, spread, mode="edge"),
                        np.ones(2 * spread + 1) / (2 * spread + 1),
                        mode="valid",
                    ),
                    axis,
                    alpha,
                )
    if mask.invert:
        alpha = 1.0 - alpha
    return (alpha * 255).round().astype(np.uint8).tobytes()


def _person_inference():
    import numpy as np

    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError as error:
        raise RenderFailed(
            "Install the optional visual runtime for person segmentation."
        ) from error
    engine = Interpreter(model_path=str(model_file()), num_threads=1)
    engine.allocate_tensors()
    inputs = engine.get_input_details()[0]
    output = engine.get_output_details()[0]["index"]

    def infer(frame):
        rgb = np.frombuffer(frame, dtype=np.uint8).reshape(1, 144, 256, 3)
        engine.set_tensor(inputs["index"], rgb.astype(np.float32) / 255)
        engine.invoke()
        return engine.get_tensor(output)[0, :, :, 0]

    return infer


def _trim_cache(cache: Path, active: Path, budget: int) -> None:
    records = sorted(
        (entry for entry in cache.glob("mask-*.gray") if not entry.is_symlink()),
        key=lambda entry: entry.stat().st_mtime_ns,
    )
    total = sum(entry.stat().st_size for entry in records)
    for entry in records:
        if total <= budget:
            return
        if entry != active:
            total -= entry.stat().st_size
            entry.unlink()
            entry.with_suffix(".misses").unlink(missing_ok=True)


def sample_png(mask: MaskSamples) -> bytes:
    size = mask.width * mask.height
    with mask.path.open("rb") as file:
        file.seek(size * (mask.frames // 2))
        gray = file.read(size)

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = b"".join(
        b"\0" + gray[n : n + mask.width] for n in range(0, size, mask.width)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(
            b"IHDR", struct.pack(">IIBBBBB", mask.width, mask.height, 8, 0, 0, 0, 0)
        )
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
