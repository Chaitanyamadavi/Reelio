import argparse
import sys
import wave
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import UUID

from reelio_core.models import MAX_TIMESTAMP_US, WordTiming

from .models import Transcript, TranscriptionOptions, TranscriptSegment


def seconds_us(seconds: float) -> int:
    value = Decimal(str(seconds))
    if not value.is_finite():
        raise ValueError("Non-finite transcription timestamp.")
    result = int((value * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
    return max(0, min(MAX_TIMESTAMP_US, result))


def parse_segments(segments, duration_us: int) -> tuple[TranscriptSegment, ...]:
    parsed = []
    for segment in segments:
        start = min(duration_us, seconds_us(segment.start))
        end = min(duration_us, seconds_us(segment.end))
        text = segment.text.strip()
        if end <= start or not text:
            continue
        words = []
        cursor = 0
        last_start = start
        for word in segment.words or ():
            token = word.word.strip()
            word_start = max(last_start, seconds_us(word.start))
            word_end = min(end, seconds_us(word.end))
            position = text.find(token, cursor)
            if token and position >= 0 and word_end > word_start:
                words.append(
                    WordTiming(text=token, start_us=word_start, end_us=word_end)
                )
                cursor = position + len(token)
                last_start = word_start
        parsed.append(
            TranscriptSegment(text=text, start_us=start, end_us=end, words=tuple(words))
        )
    return tuple(sorted(parsed, key=lambda segment: segment.start_us))


def load_model(cache: Path, options):
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
    except ImportError as error:
        raise RuntimeError(
            "Install transcription support with uv sync --project backend --extra transcription --locked."
        ) from error

    try:
        model_path = download_model(
            options.model,
            cache_dir=str(cache),
            local_files_only=not options.allow_download,
        )
    except Exception as error:
        message = (
            "The model download failed. Check the connection and available disk space."
            if options.allow_download
            else "This model is not cached. Approve its download or select a cached model."
        )
        raise RuntimeError(message) from error

    # Faster Whisper otherwise tries to fetch a fallback tokenizer even when
    # the model directory was resolved with local_files_only.
    if (
        not options.allow_download
        and not (Path(model_path) / "tokenizer.json").is_file()
    ):
        raise RuntimeError("The local speech model is missing its tokenizer.")

    return WhisperModel(
        model_path,
        device=options.device,
        compute_type="int8" if options.device == "cpu" else "int8_float16",
        cpu_threads=2,
        local_files_only=True,
    )


def transcribe_audio(model, path: Path, duration_us: int, language: str | None):
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (
            1,
            2,
            16000,
        ):
            raise ValueError("Expected mono 16 kHz PCM audio.")
        audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(
            np.float32
        )
        audio /= 32768
    if not audio.size:
        return (), language or "en"
    segments, info = model.transcribe(audio, language=language, word_timestamps=True)
    return parse_segments(segments, duration_us), info.language


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("transcript_id", type=UUID)
    parser.add_argument("asset_id", type=UUID)
    parser.add_argument("duration_us", type=int)
    parser.add_argument("--model", choices=["tiny", "base", "small"], required=True)
    parser.add_argument("--language")
    parser.add_argument("--device", choices=["cpu", "cuda"], required=True)
    parser.add_argument("--allow-download", action="store_true")
    args = parser.parse_args()
    options = TranscriptionOptions(
        model=args.model,
        language=args.language,
        device=args.device,
        allow_download=args.allow_download,
    )
    try:
        model = load_model(args.cache, options)
    except RuntimeError as error:
        sys.exit(str(error))
    try:
        segments, language = transcribe_audio(
            model, args.audio, args.duration_us, options.language
        )
        result = Transcript(
            id=args.transcript_id,
            asset_id=args.asset_id,
            model=args.model,
            language=language,
            duration_us=args.duration_us,
            segments=segments,
        )
        args.output.write_text(result.model_dump_json(), encoding="utf-8")
    except Exception:
        if args.device == "cuda":
            sys.exit(
                "GPU transcription failed. Check the CUDA and cuDNN runtime or select CPU."
            )
        sys.exit(
            "CPU transcription failed. Check the model cache and try a smaller model."
        )


if __name__ == "__main__":
    main()
