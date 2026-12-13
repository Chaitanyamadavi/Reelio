import math
import random
import struct
import wave
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from reelio_core.audio_models import (
    SOUND_LENGTHS,
    AudioClip,
    AudioMix,
    Enhancement,
    Sound,
)
from reelio_core.probe import IMAGE_FORMATS, PROBE_FORMATS

from .control import render_control
from .errors import RenderFailed

RATE = 48_000
STEREO_FLOAT_BYTES = 8
FORMATS = ",".join(sorted(PROBE_FORMATS - IMAGE_FORMATS))


def samples(microseconds: int) -> int:
    return (microseconds * RATE + 500_000) // 1_000_000


def db_gain(db: float) -> float:
    return 10 ** (db / 20)


def enhancements(settings: Enhancement) -> list[str]:
    filters = []
    if settings.speech_focus:
        filters.extend(("highpass=f=90", "lowpass=f=8200"))
    if settings.denoise:
        # afftdn's overlap-add introduces two 12.5 ms hops of delay.
        delay = RATE // 40
        filters.extend(
            (
                f"apad=pad_len={delay}",
                "afftdn=nr=9:nf=-42",
                f"atrim=start_sample={delay}",
                "asetpts=PTS-STARTPTS",
            )
        )
    if settings.compress:
        filters.append(
            "acompressor=threshold=0.125:ratio=3:attack=12:release=160:makeup=1.3"
        )
    if settings.normalize:
        filters.extend(("loudnorm=I=-16:TP=-2:LRA=11", f"aresample={RATE}"))
    return filters


def sound_wave(sound: Sound, path: Path) -> None:
    randomizer = random.Random(sound)
    count = samples(SOUND_LENGTHS[sound])
    data = bytearray()
    previous = 0.0
    for index in range(count):
        t = index / RATE
        x = index / count
        noise = randomizer.uniform(-1, 1)
        smooth = previous * 0.88 + noise * 0.12
        high = noise - smooth
        previous = smooth
        envelope = min(1, x * 50) * (1 - x) ** 1.6
        if sound == "pop":
            signal = math.sin(math.tau * (520 * t - 1700 * t * t)) * (1 - x) ** 2
        elif sound == "impact":
            signal = (
                math.sin(math.tau * (94 * t - 70 * t * t)) * 0.72 + smooth * 0.28
            ) * (1 - x) ** 3
        elif sound == "click":
            signal = (0.5 * high + 0.5 * math.sin(math.tau * 1180 * t)) * (1 - x) ** 5
        elif sound == "notification":
            signal = 0.7 * math.sin(math.tau * 660 * t) + 0.3 * math.sin(
                math.tau * 990 * t
            )
        else:
            frequency = {"whoosh": 170, "rise": 570, "transition": 310}[sound]
            envelope *= math.sin(math.pi * x)
            signal = (
                0.7 * smooth
                + 0.17 * high
                + 0.13 * math.sin(math.tau * (130 * t + frequency * t * x))
            )
        data.extend(struct.pack("<h", round(signal * envelope * 15_000)))
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", ""))
        audio.writeframes(data)


def _clip_filters(clip: AudioClip, count: int) -> list[str]:
    filters = [f"atrim=end_sample={count}", *enhancements(clip.enhancement)]
    if clip.keyframes:
        points = list(clip.keyframes)
        if points[0].offset_us:
            points.insert(
                0,
                points[0].model_copy(update={"offset_us": 0, "gain_db": clip.gain_db}),
            )
        expr = str(points[-1].gain_db)
        for left, right in reversed(list(zip(points, points[1:]))):
            start, end = left.offset_us / 1e6, right.offset_us / 1e6
            slope = (right.gain_db - left.gain_db) / (end - start)
            expr = f"if(lt(t,{end}),{left.gain_db}+({slope})*(t-{start}),{expr})"
        filters.append(f"volume='pow(10,({expr})/20)':eval=frame")
    elif clip.gain_db:
        filters.append(f"volume={db_gain(clip.gain_db):.12f}")
    if clip.fade_in_us:
        filters.append(f"afade=t=in:ss=0:ns={max(1, samples(clip.fade_in_us))}")
    if clip.fade_out_us:
        fade = min(count, max(1, samples(clip.fade_out_us)))
        filters.append(f"afade=t=out:ss={count - fade}:ns={fade}")
    return [*filters, f"apad=whole_len={count}", f"atrim=end_sample={count}"]


def _pcm_input(path: Path, *, floating: bool = True) -> list[str]:
    return [
        "-f",
        "f32le" if floating else "s16le",
        "-ar",
        str(RATE),
        "-ac",
        "2",
        "-i",
        str(path),
    ]


def _fill_loop(source: Path, target: Path, count: int, phase: int, work: Path) -> None:
    control = render_control.get()
    remaining = count * STEREO_FLOAT_BYTES
    block = source.stat().st_size
    if not block:
        raise RenderFailed("The loop source has no audio samples.")
    with source.open("rb") as audio, target.open("xb") as loop:
        audio.seek((phase * STEREO_FLOAT_BYTES) % block)
        next_check = 0
        while remaining:
            if control:
                control.check(work if remaining < next_check else None)
            chunk = audio.read(min(remaining, 256 * 1024))
            if not chunk:
                audio.seek(0)
                continue
            loop.write(chunk)
            remaining -= len(chunk)
            if next_check == 0 or remaining < next_check:
                next_check = remaining - 16 * 1024 * 1024


def prepare_audio(
    mix: AudioMix,
    work: Path,
    total_samples: int,
    media_path: Callable[[UUID], Path],
    run: Callable,
    progress: Callable[[str, int], None],
) -> list[tuple[UUID, Path, float]]:
    solo = (mix.source_solo and not mix.source_mute) or any(
        track.solo and not track.mute for track in mix.tracks
    )
    selected = [
        track
        for track in mix.tracks
        if not track.mute
        and (not solo or track.solo)
        and any(not clip.mute for clip in track.clips)
    ]
    settings = [
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-threads",
        "1",
        "-filter_threads",
        "1",
    ]
    outputs = []
    for index, track in enumerate(selected):
        progress(
            f"Preparing audio · {track.name}", 35 + round(index * 5 / len(selected))
        )
        path = work / f"mix-track-{index}.pcm"
        with path.open("xb") as output:
            for clip in track.clips:
                start = samples(clip.timeline_start_us)
                count = min(total_samples - start, samples(clip.end) - start)
                if clip.mute or count <= 0:
                    continue
                clip_path = work / "audio-clip.pcm"
                decoded = work / "audio-source.pcm"
                looped = work / "audio-loop.pcm"
                source_span = samples(clip.source_end_us - clip.source_start_us)
                phase = samples(clip.loop_offset_us)
                repeats = clip.duration_us is not None and phase + count > source_span
                source_count = source_span if repeats else count
                source_start = clip.source_start_us + (
                    0 if repeats else clip.loop_offset_us
                )
                graph = f"aresample={RATE}:async=1:first_pts=0,apad=whole_len={source_count},atrim=end_sample={source_count}"
                target = decoded if repeats else clip_path
                if not repeats:
                    graph += "," + ",".join(_clip_filters(clip, count))
                args = ["-ss", f"{source_start / 1e6:.6f}", "-threads", "1"]
                if clip.sound:
                    asset = work / f"builtin-{clip.sound}.wav"
                    if not asset.exists():
                        sound_wave(clip.sound, asset)
                    run(
                        [
                            *args,
                            "-i",
                            str(asset),
                            *settings,
                            "-af",
                            graph,
                            "-ac",
                            "2",
                            "-f",
                            "f32le",
                            str(target),
                        ]
                    )
                else:
                    assert clip.asset_id is not None
                    with media_path(clip.asset_id).open("rb") as source:
                        run(
                            [
                                *args,
                                "-protocol_whitelist",
                                "fd",
                                "-format_whitelist",
                                FORMATS,
                                "-i",
                                "fd:",
                                *settings,
                                "-af",
                                graph,
                                "-ac",
                                "2",
                                "-f",
                                "f32le",
                                str(target),
                            ],
                            source,
                        )
                if repeats:
                    _fill_loop(decoded, looped, count, phase, work)
                    decoded.unlink()
                    run(
                        [
                            *_pcm_input(looped),
                            *settings,
                            "-af",
                            ",".join(_clip_filters(clip, count)),
                            "-f",
                            "f32le",
                            str(clip_path),
                        ]
                    )
                    looped.unlink()
                if clip_path.stat().st_size != count * STEREO_FLOAT_BYTES:
                    raise RenderFailed("An audio source returned an incomplete clip.")
                output.seek(start * STEREO_FLOAT_BYTES)
                control = render_control.get()
                with clip_path.open("rb") as audio:
                    while chunk := audio.read(256 * 1024):
                        if control:
                            control.check()
                        output.write(chunk)
                clip_path.unlink()
        if path.stat().st_size > 0:
            outputs.append((track.id, path, track.gain_db))
    return outputs


def mix_graph(
    mix: AudioMix, tracks: list[tuple[UUID, Path, float]], first_input: int, length: int
) -> tuple[list[str], list[str]]:
    inputs, filters = [], []
    solo = (mix.source_solo and not mix.source_mute) or any(
        track.solo and not track.mute for track in mix.tracks
    )
    if mix.source_mute or (solo and not mix.source_solo):
        source_filters = ["volume=0"]
    else:
        source_filters = [
            *enhancements(mix.source_enhancement),
            f"volume={db_gain(mix.source_gain_db):.12f}",
        ]
    filters.append(
        f"[1:a]{','.join(source_filters)},apad=whole_len={length},atrim=end_sample={length}[sourceaudio]"
    )
    names = {None: "sourceaudio"}
    for input_id, (track_id, path, gain) in enumerate(tracks, first_input):
        name = f"trackaudio{input_id}"
        names[track_id] = name
        inputs.extend(_pcm_input(path))
        filters.append(
            f"[{input_id}:a]volume={db_gain(gain):.12f},apad=whole_len={length},atrim=end_sample={length}[{name}]"
        )
    if (
        (duck := mix.ducking)
        and duck.music_track_id in names
        and duck.dialogue_track_id in names
    ):
        dialogue, music = names[duck.dialogue_track_id], names[duck.music_track_id]
        filters.append(f"[{dialogue}]asplit=2[dialoguemix][duckkey]")
        filters.append(
            f"[{music}][duckkey]sidechaincompress=threshold={max(0.00097563, db_gain(duck.threshold_db)):.9f}"
            f":ratio={duck.intensity}:attack={duck.attack_ms}:release={duck.release_ms}:detection=rms[duckedmusic]"
        )
        names[duck.dialogue_track_id] = "dialoguemix"
        names[duck.music_track_id] = "duckedmusic"
    combined = "".join(f"[{name}]" for name in names.values())
    filters.append(
        f"{combined}amix=inputs={len(names)}:normalize=0:duration=first,"
        f"alimiter=limit=0.87:level=0:latency=1,apad=whole_len={length},"
        f"atrim=end_sample={length},asetpts=N/SR/TB[audiomix]"
    )
    return inputs, filters
