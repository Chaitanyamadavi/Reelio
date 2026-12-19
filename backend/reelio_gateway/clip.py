"""Optional, offline CLIP image and text towers. Never download weights at runtime."""

import base64
import hashlib
import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from reelio_core.errors import InvalidEdit
from reelio_core.store import media_fingerprint


@lru_cache(maxsize=3)
def _digest(path, identity):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class ClipEncoder:
    def __init__(self):
        root = os.environ.get("REELIO_CLIP_DIR")
        if not root:
            raise InvalidEdit("Set REELIO_CLIP_DIR to the local CLIP model directory.")
        self.files = {
            key: Path(root) / name
            for key, name in (
                ("image", "onnx/vision_model_quantized.onnx"),
                ("text", "onnx/text_model_quantized.onnx"),
                ("tokenizer", "tokenizer.json"),
            )
        }
        if not all(p.is_file() for p in self.files.values()):
            raise InvalidEdit("The local CLIP model or tokenizer is missing.")
        self.version = "".join(
            _digest(p, media_fingerprint(p)) for p in self.files.values()
        )
        self.sessions = {}

    def _encode(self, tower, inputs):
        try:
            import onnxruntime as ort

            if tower not in self.sessions:
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1
                opts.inter_op_num_threads = 1
                opts.enable_cpu_mem_arena = False
                opts.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_DISABLE_ALL
                )
                self.sessions[tower] = ort.InferenceSession(
                    str(self.files[tower]),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
            vector = self.sessions[tower].run([tower + "_embeds"], inputs)[0][0]
            length = np.linalg.norm(vector)
            if vector.shape != (512,) or not np.isfinite(length) or not length:
                raise ValueError
            return vector / length
        except Exception as exc:
            raise InvalidEdit(
                "CLIP inference failed. Check the intelligence extra and local ONNX models."
            ) from exc

    def image(self, rgb):
        try:
            import cv2
        except ImportError as exc:
            raise InvalidEdit("Install the intelligence extra for CLIP.") from exc
        h, w = rgb.shape[:2]
        edge = min(w, h)
        x, y = (w - edge) // 2, (h - edge) // 2
        crop = cv2.resize(
            rgb[y : y + edge, x : x + edge], (224, 224), interpolation=cv2.INTER_CUBIC
        )
        data = (crop / 255.0 - (0.48145466, 0.4578275, 0.40821073)) / (
            0.26862954,
            0.26130258,
            0.27577711,
        )
        vector = self._encode(
            "image", {"pixel_values": data.transpose(2, 0, 1)[None].astype(np.float32)}
        )
        return base64.b64encode(vector.astype("<f2").tobytes()).decode("ascii")

    def text(self, query):
        try:
            from tokenizers import Tokenizer

            tokenizer = Tokenizer.from_file(str(self.files["tokenizer"]))
            tokenizer.enable_truncation(max_length=77)
            ids = tokenizer.encode(query).ids
        except Exception as exc:
            raise InvalidEdit(
                "CLIP requires the local tokenizer and intelligence extra."
            ) from exc
        return self._encode("text", {"input_ids": np.array([ids], dtype=np.int64)})
