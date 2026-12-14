"""Create a repeatable, synthetic Cut + Typography + Motion + Audio comparison."""

import argparse
import asyncio
import math
import os
import shutil
import subprocess
from pathlib import Path
from struct import iter_unpack
from threading import Event
from time import monotonic
from uuid import UUID

from reelio_core.audio import (
    AddAudio,
    SetDucking,
    SoundDesign,
    SourceSettings,
    apply_audio,
)
from reelio_core.audio_models import Ducking, Enhancement
from reelio_core.cut import AddClip, SplitClip
from reelio_core.models import (
    FrameRate,
    ProjectSettings,
    Resolution,
    TextElement,
    Timeline,
)
from reelio_core.motion import add_motion, add_transition, make_preset
from reelio_core.motion_models import Transition
from reelio_core.scene_models import Layer, Scene
from reelio_core.store import ProjectStore
from reelio_core.typography import add_text, caption_style

from .control import RenderControl, render_control
from .ffmpeg import build_plan, render_mp4

DEFAULT_DIRECTORY = Path(__file__).resolve().parents[2] / "artifacts" / "audio-demo"
FIRST_LINE = "Reelio keeps dialogue clear while music plays underneath."
SECOND_LINE = "Sound effects land precisely on the edit."


def ffmpeg(*options: str, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        [os.environ.get("REELIO_FFMPEG", "ffmpeg"), "-v", "error", *options],
        check=True,
        capture_output=capture,
        timeout=45,
    )


async def prepare(destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    store = ProjectStore(destination / "projects")
    project = store.create(
        "Reelio Audio Engine demo",
        ProjectSettings(
            resolution=Resolution(width=640, height=360),
            frame_rate=FrameRate(numerator=24, denominator=1),
        ),
    )
    revision = 0

    async def ingest(filename):
        async def chunks():
            with (destination / filename).open("rb") as source:
                while data := source.read(256 * 1024):
                    yield data

        return await store.import_media(project.id, filename, chunks())

    def edit(operation) -> Timeline:
        nonlocal revision
        state = store.edit_timeline(project.id, revision, operation)
        revision = state.revision
        return state.timeline

    narration = "Narrated source.mp4"
    music_file = "Synth music bed.wav"
    ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x152137:s=640x360:r=24:d=10",
        "-f",
        "lavfi",
        "-i",
        f"flite=text='{FIRST_LINE}':voice=slt",
        "-f",
        "lavfi",
        "-i",
        f"flite=text='{SECOND_LINE}':voice=slt",
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        "[1:a]aresample=48000,adelay=650[a];[2:a]aresample=48000,adelay=5650[b];"
        "[a][b]amix=inputs=2:normalize=0,apad,atrim=duration=10[dialogue]",
        "-map",
        "0:v",
        "-map",
        "[dialogue]",
        "-threads",
        "1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(destination / narration),
    )
    ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        "aevalsrc=0.15*sin(2*PI*180*t)+0.05*sin(2*PI*270*t)*(0.72+0.28*sin(2*PI*2*t))+0.025*sin(2*PI*360*t):s=48000:d=10",
        "-c:a",
        "pcm_s16le",
        str(destination / music_file),
    )

    video, music = await ingest(narration), await ingest(music_file)
    picture = edit(AddClip(asset_id=video.id)).tracks[0].clips[0]
    first, second = (
        edit(SplitClip(clip_id=picture.id, timeline_time_us=5_000_000)).tracks[0].clips
    )
    edit(
        lambda p: add_transition(
            p,
            Transition(
                kind="fade_through_colour",
                from_clip_id=first.id,
                to_clip_id=second.id,
                duration_us=500_000,
            ),
        )
    )
    for start, end, line in (
        (650_000, 4_400_000, FIRST_LINE),
        (5_650_000, 8_950_000, SECOND_LINE),
    ):
        edit(
            lambda p: add_text(
                p,
                TextElement(
                    asset_id=video.id,
                    text=line,
                    start_us=start,
                    end_us=end,
                    style=caption_style("bold", font_size=28),
                ),
            )
        )
    edit(
        lambda p: add_motion(
            p, make_preset("cinematic_title", 200_000, 1_650_000, text="Reelio Audio")
        )
    )
    edit(
        lambda p: add_motion(
            p,
            make_preset(
                "minimal_lower_third",
                5_800_000,
                7_200_000,
                text="A mix that follows the edit",
            ),
        )
    )

    with_music = edit(
        lambda p: apply_audio(
            p,
            AddAudio(
                operation="add_clip",
                asset_id=music.id,
                role="music",
                gain_db=-14,
            ),
        )
    )
    music_track = with_music.audio.tracks[0]
    edit(
        lambda p: apply_audio(
            p,
            SourceSettings(
                operation="source_settings",
                enhancement=Enhancement(
                    normalize=True, compress=True, denoise=True, speech_focus=True
                ),
            ),
        )
    )
    edit(
        lambda p: p.timeline.model_copy(
            update={
                "scenes": (
                    Scene(
                        name="Mix chapter",
                        start_us=4_000_000,
                        duration_us=700_000,
                        width=640,
                        height=360,
                        layers=(Layer(kind="text", text="Clear dialogue"),),
                        background={"transparent": True},
                    ),
                )
            }
        )
    )
    edit(
        lambda p: apply_audio(
            p, SoundDesign(operation="sound_design", include_scenes=True)
        )
    )
    final_mix = edit(
        lambda p: apply_audio(
            p,
            SetDucking(
                operation="ducking",
                configuration=Ducking(music_track_id=music_track.id, threshold_db=-33),
            ),
        )
    )
    (destination / "project-id.txt").write_text(f"{project.id}\n", encoding="utf-8")
    print(
        f"Project {project.id} at revision {revision}, {len(final_mix.audio.tracks)} independent tracks"
    )


def render(destination: Path, variant: str, *, without_motion: bool = False):
    store = ProjectStore(destination / "projects")
    identifier = (destination / "project-id.txt").read_text().strip()
    snapshot = store.project_snapshot(UUID(identifier))
    project = snapshot.project
    if variant == "baseline":
        project = project.model_copy(
            update={"timeline": project.timeline.model_copy(update={"audio": None})}
        )
    elif variant == "dialogue":
        mix = project.timeline.audio.model_copy(update={"ducking": None, "tracks": ()})
        project = project.model_copy(
            update={"timeline": project.timeline.model_copy(update={"audio": mix})}
        )
    elif variant == "unducked":
        mix = project.timeline.audio.model_copy(update={"ducking": None})
        project = project.model_copy(
            update={"timeline": project.timeline.model_copy(update={"audio": mix})}
        )
    if without_motion:
        timeline = project.timeline.model_copy(update={"motion": (), "transitions": ()})
        project = project.model_copy(update={"timeline": timeline})
        variant += "-without-motion"
    output = destination / f"{variant}.mp4"
    output.unlink(missing_ok=True)
    clock = monotonic()
    token = render_control.set(RenderControl("eco", Event()))
    try:
        render_mp4(
            build_plan(project),
            lambda asset: store.media_path(project.id, asset),
            output,
            os.environ.get("REELIO_FFMPEG", "ffmpeg"),
        )
    finally:
        render_control.reset(token)
    print(f"Eco {variant}: {monotonic() - clock:.2f}s · {output}")


def verify(destination: Path, *, without_motion: bool = False):
    suffix = "-without-motion" if without_motion else ""

    def audio(variant: str) -> list[int]:
        result = ffmpeg(
            "-i",
            str(destination / f"{variant}{suffix}.mp4"),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "-",
            capture=True,
        )
        return [value for (value,) in iter_unpack("<h", result.stdout)]

    def bed_level(data: list[int], start: float, end: float) -> float:
        window = data[round(start * 8000) : round(end * 8000)]
        basis = math.tau * 180 / 8000
        sine = sum(
            value * math.sin(index * basis) for index, value in enumerate(window)
        )
        cosine = sum(
            value * math.cos(index * basis) for index, value in enumerate(window)
        )
        return 20 * math.log10(
            max(1e-8, 2 * math.hypot(sine, cosine) / len(window) / 32768)
        )

    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise RuntimeError("FFprobe is required to verify the demonstration exports.")
    for variant in ("baseline", "mix", "unducked"):
        probe = subprocess.check_output(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,start_time,duration",
                "-of",
                "compact",
                str(destination / f"{variant}{suffix}.mp4"),
            ],
            text=True,
            timeout=15,
        )
        print(variant + "\n" + probe.rstrip())
    mixed, unducked, dialogue = audio("mix"), audio("unducked"), audio("dialogue")
    music_with_ducking = [sample - voice for sample, voice in zip(mixed, dialogue)]
    music_without_ducking = [
        sample - voice for sample, voice in zip(unducked, dialogue)
    ]
    baseline = audio("baseline")

    def delay_samples(start: float, end: float) -> int:
        origin = round(start * 8000)
        reference = baseline[origin : round(end * 8000)]

        def similarity(offset: int) -> float:
            window = mixed[origin + offset : origin + offset + len(reference)]
            norm = math.sqrt(sum(value * value for value in window))
            return sum(a * b for a, b in zip(reference, window)) / (norm or 1)

        return max(range(-256, 257), key=similarity)

    alignment = [delay_samples(0.8, 2.2), delay_samples(5.9, 7.5)]
    print(
        "Dialogue offset relative to the original picture soundtrack: "
        + ", ".join(f"{value / 8:+.2f} ms" for value in alignment)
    )
    peak_dbfs = 20 * math.log10(max(map(abs, mixed)) / 32768)
    active_delta = bed_level(music_with_ducking, 1.40, 2.05) - bed_level(
        music_without_ducking, 1.40, 2.05
    )
    quiet_delta = bed_level(music_with_ducking, 4.45, 4.95) - bed_level(
        music_without_ducking, 4.45, 4.95
    )
    print(f"Mixed decoded duration {len(mixed) / 8000:.3f}s, peak {peak_dbfs:.2f} dBFS")
    print(
        f"180 Hz music component with ducking: {active_delta:+.2f} dB during dialogue, {quiet_delta:+.2f} dB in the gap"
    )

    if (
        abs(len(mixed) / 8000 - 10) > 0.04
        or peak_dbfs >= 0
        or active_delta > -3
        or abs(quiet_delta) > 1
        or max(map(abs, alignment)) > 16
    ):
        raise RuntimeError("The demo failed the duration, clipping or ducking checks.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("prepare", "baseline", "mix", "unducked", "dialogue", "verify"),
    )
    parser.add_argument("--destination", type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument(
        "--without-motion",
        action="store_true",
        help="Isolate audio overhead with the same cuts and captions but no Chromium work.",
    )
    args = parser.parse_args()
    destination = args.destination.resolve()
    if args.action == "prepare":
        asyncio.run(prepare(destination))
    elif args.action == "verify":
        verify(destination, without_motion=args.without_motion)
    else:
        render(destination, args.action, without_motion=args.without_motion)


if __name__ == "__main__":
    main()
