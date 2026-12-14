"""Render original clipping presets from generated footage and narration."""

import argparse
import json
import shutil
import subprocess
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from reelio_clipping.analysis import AnalysisJobs, store_input
from reelio_clipping.candidates import mutate
from reelio_clipping.models import (
    AnalysisRequest,
    NewCandidate,
    Output,
    Produce,
    TranscriptInput,
)
from reelio_clipping.production import produce
from reelio_clipping.repository import Repository
from reelio_core.models import ProjectSettings, TimedText, WordTiming
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs

EXAMPLES = {
    "clean-podcast": "One sheet of paper",
    "dynamic-podcast": "What changes the light?",
    "gaming-highlights": "The final fold",
    "educational-short": "How a fold shapes light",
    "interview-highlights": "Designing with paper",
    "cinematic-story": "From paper to light",
    "minimal-talking-head": "Fold study",
    "product-highlights": "Meet the Fold Lamp",
    "kinetic-caption-reel": "The fold changes everything",
    "creator-process-reel": "Making a paper lamp",
    "rapid-product-reel": "The Fold Lamp",
    "micro-story-reel": "A lamp from one sheet",
    "recap-montage": "Fold study",
}
SHOTS = (
    (
        "THE SHEET",
        "It starts with one sheet of paper.",
        "E9E3CC",
        "F5E9AA",
        "37260C",
        155,
    ),
    ("THE FOLD", "A single fold draws the light in.", "431967", "5D28A6", "F5D9FF", 87),
    (
        "THE GLOW",
        "Turn it around to see a softer glow.",
        "F4BD77",
        "F3E9C4",
        "491C1B",
        113,
    ),
    ("THE LAMP", "The fold becomes the lamp.", "162B43", "274166", "F7E1A6", 104),
)
POSTER_SEEK = {
    "clean-podcast": "1.4",
    "dynamic-podcast": "4",
    "gaming-highlights": "7",
    "educational-short": "0.65",
    "interview-highlights": "4.8",
    "cinematic-story": "8.4",
    "minimal-talking-head": "6.5",
    "product-highlights": "10.6",
    "kinetic-caption-reel": "2.2",
    "creator-process-reel": "5",
    "rapid-product-reel": "8",
    "micro-story-reel": "10",
    "recap-montage": "10",
}
SHOT_US = 3_000_000


def command(binary, *args):
    return subprocess.check_output([binary, *map(str, args)], text=True, timeout=90)


def ffmpeg(*args):
    command("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args)


def probe(path, entries):
    return json.loads(
        command("ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", path)
    )


def fixture(work, beat_sync):
    cues = []
    for index, (label, line, dark, light, ink, width) in enumerate(SHOTS):
        voice = work / f"voice-{index}.wav"
        ffmpeg("-f", "lavfi", "-i", f"flite=text={line}:voice=slt", voice)
        length = round(
            float(probe(voice, "format=duration")["format"]["duration"]) * 1_000_000
        )
        start = index * SHOT_US + 320_000
        end = min(start + length, (index + 1) * SHOT_US)
        words = line.split()
        cues.append(
            TimedText(
                text=line,
                start_us=start,
                end_us=end,
                words=tuple(
                    WordTiming(
                        text=word,
                        start_us=start + n * (end - start) // len(words),
                        end_us=start + (n + 1) * (end - start) // len(words),
                    )
                    for n, word in enumerate(words)
                ),
            )
        )
        art = ",".join(
            (
                "drawgrid=w=24:h=24:t=1:c=white@0.12",
                f"drawbox=x=(iw-{width})/2:y=172:w={width}:h=238:c=0x{ink}@0.88:t=fill",
                f"drawbox=x=(iw-{width})/2+15:y=187:w={width - 30}:h=208:c=0x{light}@0.8:t=fill",
                f"drawbox=x=iw/2-1:y=187:w=2:h=208:c=0x{ink}@0.7:t=fill",
                f"drawtext=text=FORM STUDIES  /  0{index + 1}:x=22:y=55:fontsize=14:fontcolor=0x{ink}",
                f"drawtext=text={label}:x=(w-tw)/2:y=107:fontsize=27:fontcolor=0x{ink}",
            )
        )
        gradient = (
            f"gradients=s=360x640:r=24:c0=0x{dark}:c1=0x{light}:speed=0.04:seed=42:d=3"
        )
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            gradient,
            "-i",
            voice,
            "-vf",
            art,
            "-af",
            "adelay=320,apad",
            "-t",
            "3",
            "-ar",
            "48000",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            work / f"shot-{index}.mp4",
        )
    playlist = work / "shots.txt"
    playlist.write_text(
        "".join(f"file 'shot-{index}.mp4'\n" for index in range(len(SHOTS))),
        encoding="utf-8",
    )
    narrated = work / "Fold Lamp.mp4"
    silent = work / "Fold Lamp silent.mp4"
    music = work / "Fold percussion.wav"
    ffmpeg("-f", "concat", "-safe", "1", "-i", playlist, "-c", "copy", narrated)
    ffmpeg("-i", narrated, "-c:v", "copy", "-an", silent)
    percussion = work / "percussion.wav"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "aevalsrc=0.55*sin(2*PI*74*t)*exp(-22*mod(t\\,0.5))+0.14*sin(2*PI*294*t)*exp(-12*mod(t\\,0.5)):s=48000:d=14",
        percussion,
    )
    if beat_sync:
        ffmpeg("-i", percussion, "-af", "adelay=290", music)
    else:
        percussion.rename(music)
    return narrated, silent, music, tuple(cues)


def wait(load):
    deadline = monotonic() + 90
    while monotonic() < deadline:
        result = load()
        if result.status == "succeeded":
            return result
        if result.status not in {"queued", "running"}:
            raise RuntimeError(str(result))
        sleep(0.15)
    raise TimeoutError("Reelio did not finish the example")


def broll_fixture(work):
    """Make a close-up with a test tone that should never enter the main mix."""
    detail = work / "Paper detail.mp4"
    graphics = (
        "drawgrid=w=19:h=19:t=1:c=white@0.18,"
        "drawbox=x=54:y=133:w=251:h=322:c=0x342366:t=fill,"
        "drawbox=x=80:y=165:w=199:h=258:c=0xF7DAA6:t=fill,"
        "drawbox=x=176:y=165:w=3:h=258:c=0x765E59:t=fill,"
        "drawtext=text=PAPER CLOSE-UP:x=(w-tw)/2:y=78:fontsize=23:fontcolor=white"
    )
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=0x6958A0:s=360x640:r=24:d=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=985:sample_rate=48000:duration=3",
        "-vf",
        graphics,
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-c:a",
        "aac",
        detail,
    )
    return detail


def build(destination, selected, beat_sync, broll):
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="reelio-short-demo-") as temporary:
        work = Path(temporary)
        narrated, silent, music, cues = fixture(work, beat_sync)
        store = ProjectStore(work / "projects")
        project = store.create("Fold Lamp", ProjectSettings())
        video, montage, track = store.import_generated(
            project.id, (narrated, silent, music), lambda: None
        )
        broll_ids = ()
        if broll:
            (detail,) = store.import_generated(
                project.id, (broll_fixture(work),), lambda: None
            )
            broll_ids = (detail.id,)
        repo = Repository(store, project.id)
        store_input(repo, video, TranscriptInput(asset_id=video.id, cues=cues))
        analysis = AnalysisJobs("ffmpeg", work)
        exports = ExportJobs()
        try:
            tasks = {}
            for source, speech in ((video, "provided"), (montage, "none")):
                job = analysis.start(
                    store,
                    project.id,
                    AnalysisRequest(asset_ids=(source.id,), speech=speech),
                )
                wait(partial(analysis.status, repo, job.id))
                request = NewCandidate(
                    revision=0,
                    asset_id=source.id,
                    start_us=0,
                    end_us=12_000_000,
                )
                mutate(repo, job.id, (source,), request)
                tasks[source.id] = (job.id, request.id)
            report = {}
            for key in selected:
                hook = EXAMPLES[key]
                recap = key == "recap-montage"
                job_id, candidate_id = tasks[(montage if recap else video).id]
                result = produce(
                    store,
                    repo,
                    job_id,
                    Produce(
                        revision=1,
                        candidate_ids=(candidate_id,),
                        style_id=key,
                        hook="" if recap else hook,
                        title=hook,
                        keywords=("paper", "fold", "light", "glow")
                        if key == "dynamic-podcast"
                        else (),
                        closing="Fold / Form Study",
                        music_id=track.id if recap else None,
                        beat_sync=beat_sync and recap,
                        broll_ids=broll_ids if not recap else (),
                        output=Output(width=288, fps=24, target="instagram-reels"),
                    ),
                ).items[0]
                if result.short is None:
                    raise RuntimeError(f"{key}: {result.error}")
                short = result.short
                timeline = store.load(short.project_id).timeline
                queued = exports.start(store, short.project_id, short.revision)
                ready = wait(partial(exports.get, short.project_id, queued.id))
                if broll and not recap:
                    if not result.broll_placements:
                        raise RuntimeError(result.warning)
                    name = f"{key}-broll"
                else:
                    name = f"{key}-beat-sync" if beat_sync and recap else key
                target = destination / f"{name}.mp4"
                shutil.copyfile(
                    exports.output(store, short.project_id, ready.id), target
                )
                ffmpeg(
                    "-ss",
                    POSTER_SEEK[key],
                    "-i",
                    target,
                    "-frames:v",
                    "1",
                    "-q:v",
                    "75",
                    destination / f"{name}.webp",
                )
                report[key] = {
                    "file": probe(
                        target,
                        "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames:format=duration",
                    ),
                    "cuts": len(timeline.tracks[0].clips) - 1,
                    "cut_times_us": [
                        clip.timeline_start_us for clip in timeline.tracks[0].clips[1:]
                    ],
                    "beat_aligned_cuts": result.beat_aligned_cuts,
                    "warning": result.warning,
                    "broll": [
                        {
                            "name": scene.name,
                            "start_us": scene.start_us,
                            "duration_us": scene.duration_us,
                        }
                        for scene in timeline.scenes
                        if scene.name.startswith("B-roll")
                    ],
                    "transitions": len(timeline.transitions),
                    "captions": len(timeline.text),
                }
            print(json.dumps(report, indent=2))
        finally:
            exports.shutdown()
            analysis.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--style", choices=tuple(EXAMPLES), action="append")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--beat-sync", action="store_true")
    modes.add_argument("--broll", action="store_true")
    args = parser.parse_args()
    defaults = (
        ("recap-montage",)
        if args.beat_sync
        else ("kinetic-caption-reel",)
        if args.broll
        else EXAMPLES
    )
    build(args.destination, args.style or defaults, args.beat_sync, args.broll)
