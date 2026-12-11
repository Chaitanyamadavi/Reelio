"""Build and measure five original Scene Engine demonstration projects on Linux."""

import argparse
import json
import os
import resource
import shutil
import subprocess
from contextlib import contextmanager
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from uuid import UUID

from reelio_capture.jobs import CaptureJobs
from reelio_core.audio_models import AudioClip, AudioMix, AudioTrack
from reelio_core.camera_models import CameraEffect, CameraKeyframe
from reelio_core.capture import (
    CaptureRequest,
    Cursor,
    Recording,
    Screenshot,
    Scroll,
    Target,
    Viewport,
    Wait,
)
from reelio_core.cut import AddClip, TrimClip, apply_cut
from reelio_core.models import (
    FrameRate,
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
)
from reelio_core.motion import make_preset
from reelio_core.motion_models import Keyframe, MotionProperties, Transform
from reelio_core.scene import ApplySkill, ApplyTemplate, edit_scenes, make_scene
from reelio_core.scene_models import (
    Background,
    Brand,
    Layer,
    Scene,
    SceneTransition,
    TemplateOptions,
)
from reelio_core.store import ProjectStore
from reelio_core.visual_models import ColorControls, Grade, VisualSettings

from .jobs import ExportJobs

FIXTURE = Path(__file__).resolve().parents[1] / "reelio_capture"


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/fixture.html":
            self.send_error(404)
            return
        page = (FIXTURE / "fixture.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *_args):
        pass


@contextmanager
def website():
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        previous = os.environ.get("REELIO_CAPTURE_DEV_ORIGINS")
        os.environ["REELIO_CAPTURE_DEV_ORIGINS"] = origin
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield origin + "/fixture.html"
        finally:
            server.shutdown()
            worker.join()
            if previous is None:
                os.environ.pop("REELIO_CAPTURE_DEV_ORIGINS", None)
            else:
                os.environ["REELIO_CAPTURE_DEV_ORIGINS"] = previous


def process_tree_rss():
    raw = subprocess.check_output(["ps", "-eo", "pid=,ppid=,rss="], text=True)
    rows = [tuple(map(int, row.split())) for row in raw.splitlines()]
    tree = {os.getpid()}
    while True:
        additions = {pid for pid, parent, _ in rows if parent in tree} - tree
        if not additions:
            break
        tree |= additions
    return sum(rss for pid, _, rss in rows if pid in tree)


def cpu():
    usage = [
        resource.getrusage(scope)
        for scope in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    ]
    return sum(info.ru_utime + info.ru_stime for info in usage)


def timed(name, action, report):
    stop = Event()
    peak = process_tree_rss()

    def measure():
        nonlocal peak
        while not stop.wait(0.20):
            peak = max(peak, process_tree_rss())

    sampler = Thread(target=measure, daemon=True)
    start, cpu_start = monotonic(), cpu()
    sampler.start()
    try:
        result = action()
    finally:
        elapsed, used = monotonic() - start, cpu() - cpu_start
        stop.set()
        sampler.join()
    measurements = {
        "wall_s": round(elapsed, 2),
        "cpu_percent_one_core": round(100 * used / elapsed, 1),
        "peak_tree_rss_mib": round(peak / 1024, 1),
    }
    report[name] = measurements
    print(name, json.dumps(measurements), flush=True)
    return result


def wait_status(load):
    deadline = monotonic() + 600
    while monotonic() < deadline:
        job = load()
        if job.status == "succeeded":
            return job
        if job.status in {"failed", "cancelled"}:
            raise RuntimeError(job.error or job.status)
        sleep(0.15)
    raise TimeoutError("The demonstration job did not finish.")


def run(ffmpeg, *args):
    return subprocess.check_output(
        [ffmpeg, "-nostdin", "-v", "error", "-filter_threads", "1", *map(str, args)]
    )


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep verified outputs and finish remaining demos.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        choices=range(1, 6),
        default=5,
        help="Stop after this numbered demonstration.",
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    ffmpeg = os.environ.get("REELIO_FFMPEG", "ffmpeg")
    ffprobe = os.environ.get("REELIO_FFPROBE", "ffprobe")
    projects = ProjectStore(output / "projects", ffprobe)
    settings = ProjectSettings(
        resolution=Resolution(width=480, height=270),
        frame_rate=FrameRate(numerator=12, denominator=1),
    )
    captures = CaptureJobs(ffmpeg)
    exports = ExportJobs(ffmpeg)
    receipt = output / "verification.json"
    existing = (
        json.loads(receipt.read_text()) if args.resume and receipt.is_file() else {}
    )
    report = existing.get("benchmarks", {})
    verification = existing.get("videos", {})

    def completed(name):
        return (
            args.resume and name in verification and (output / f"{name}.mp4").is_file()
        )

    def saved_project(name):
        return projects.load(UUID(verification[name]["project_id"]))

    def change(project, transform):
        state = projects.timeline_state(project.id)
        projects.edit_timeline(project.id, state.revision, transform)
        return projects.load(project.id)

    def capture(project, plan):
        approval = captures.approve(projects, project.id, plan)
        job = captures.start(projects, project.id, approval, plan.kind)
        return wait_status(lambda: captures.get(project.id, job.id))

    def export(project, name, measurement=None, with_frames=True):
        index = projects.timeline_state(project.id)
        assets = {
            str(asset.id): digest(projects.media_path(project.id, asset.id))
            for asset in project.assets
        }
        stages = []

        def execute():
            job = exports.start(projects, project.id, index.revision, mode="eco")

            def status():
                current = exports.get(project.id, job.id)
                if current.stage and current.stage not in stages:
                    stages.append(current.stage)
                return current

            return wait_status(status)

        job = timed(measurement or name, execute, report)
        path = output / f"{name}.mp4"
        shutil.copyfile(exports.output(projects, project.id, job.id), path)
        assert assets == {
            str(asset.id): digest(projects.media_path(project.id, asset.id))
            for asset in project.assets
        }
        probe = json.loads(
            subprocess.check_output(
                [ffprobe, "-v", "error", "-show_streams", "-of", "json", path]
            )
        )
        video, audio = probe["streams"]
        seconds = float(video["duration"])
        assert (video["width"], video["height"]) == (480, 270)
        assert int(video["nb_frames"]) == round(seconds * 12)
        assert abs(float(audio["duration"]) - seconds) < 0.04
        verification[name] = {
            "project_id": str(project.id),
            "revision": index.revision,
            "size": [video["width"], video["height"]],
            "frames": int(video["nb_frames"]),
            "video_s": seconds,
            "audio_s": float(audio["duration"]),
            "source_sha256": assets,
            "stages": stages,
        }
        if with_frames:
            for position, time in (
                ("opening", min(1, seconds / 4)),
                ("middle", seconds * 0.55),
                ("closing", seconds - 0.5),
            ):
                run(
                    ffmpeg,
                    "-y",
                    "-ss",
                    round(time, 3),
                    "-i",
                    path,
                    "-frames:v",
                    1,
                    "-threads",
                    1,
                    "-update",
                    1,
                    output / f"{name}-{position}.png",
                )
        (output / "verification.json").write_text(
            json.dumps({"benchmarks": report, "videos": verification}, indent=2)
        )
        return path

    with TemporaryDirectory(prefix="reelio-scene-source-") as directory:
        work = Path(directory)
        tone = work / "studio-tone.wav"
        video = work / "synthetic-footage.mp4"
        run(
            ffmpeg,
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=196:sample_rate=48000:duration=20",
            "-af",
            "volume=0.12,afade=t=in:d=0.4,afade=t=out:st=19:d=1",
            tone,
        )
        run(
            ffmpeg,
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=480x270:rate=12:duration=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            1,
            video,
        )
        if not completed("01-canvas-introduction"):
            intro = projects.create("Canvas introduction", settings)
            (sound,) = projects.import_generated(intro.id, [tone], lambda: None)

            def introduction(project):
                opening = make_scene(
                    project,
                    "hero-introduction",
                    TemplateOptions(
                        title="Make space for ideas",
                        subtitle="Fieldnotes Studio",
                        duration_us=10_000_000,
                    ),
                    0,
                )
                animation = make_preset(
                    "animated_statistic",
                    0,
                    7_000_000,
                    properties=MotionProperties(text="ideas in one place", to_value=12),
                    transform=Transform(width=93, height=90),
                )
                layers = (
                    *opening.layers,
                    Layer(
                        name="Animated statistic",
                        kind="motion",
                        motion=animation,
                        start_us=2_000_000,
                        transform=Transform(y=81, width=30, height=24),
                    ),
                    Layer(
                        name="Music bed",
                        kind="audio",
                        asset_id=sound.id,
                        audio_role="music",
                    ),
                )
                return project.timeline.model_copy(
                    update={"scenes": (opening.model_copy(update={"layers": layers}),)}
                )

            intro = change(intro, introduction)
            export(intro, "01-canvas-introduction", "empty_canvas_cold")
        if not completed("01-canvas-cached"):
            export(
                saved_project("01-canvas-introduction"),
                "01-canvas-cached",
                "empty_canvas_frame_cache",
                with_frames=False,
            )
        if args.limit == 1:
            return

        if not completed("02-website-walkthrough"):
            walkthrough = projects.create("Fieldnotes website walkthrough", settings)
            with website() as url:
                timed(
                    "screenshot_capture",
                    lambda: capture(
                        walkthrough,
                        CaptureRequest(
                            url=url,
                            viewport=Viewport(preset="custom", width=960, height=600),
                            steps=(Screenshot(operation="screenshot", full_page=True),),
                        ),
                    ),
                    report,
                )
                capture_video = timed(
                    "browser_interaction_recording",
                    lambda: capture(
                        walkthrough,
                        CaptureRequest(
                            url=url,
                            kind="record",
                            viewport=Viewport(preset="custom", width=960, height=600),
                            steps=(
                                Recording(
                                    operation="record",
                                    duration_ms=2400,
                                    actions=(
                                        Cursor(operation="cursor", x=105, y=260),
                                        Target(
                                            operation="highlight", selector="#feature"
                                        ),
                                        Target(operation="click", selector="#toggle"),
                                        Wait(operation="wait", ms=280),
                                        Scroll(operation="scroll", pixels=280, ms=480),
                                    ),
                                ),
                            ),
                        ),
                    ),
                    report,
                )
            options = TemplateOptions(
                title="Explore Fieldnotes",
                subtitle="A workspace for your next plan",
                detail="Open your workspace",
                duration_us=3_000_000,
                assets=capture_video.assets,
            )
            walkthrough = change(
                walkthrough,
                lambda project: edit_scenes(
                    project.model_copy(
                        update={
                            "timeline": project.timeline.model_copy(
                                update={
                                    "brand": Brand(
                                        primary="#6549CD",
                                        accent="#91F1CC",
                                        background="#161629",
                                    )
                                }
                            )
                        }
                    ),
                    ApplySkill(
                        operation="skill", skill="website-showcase", options=options
                    ),
                ),
            )
            export(
                walkthrough, "02-website-walkthrough", "multi_scene_with_browser_video"
            )

        if args.limit == 2:
            return

        walkthrough = saved_project("02-website-walkthrough")
        screen_asset = next(
            asset for asset in walkthrough.assets if asset.kind == "image"
        )
        png = work / "fieldnotes.png"
        shutil.copyfile(projects.media_path(walkthrough.id, screen_asset.id), png)

        if not completed("03-device-showcase"):
            devices = projects.create("Original device mockups", settings)
            (screenshot,) = projects.import_generated(devices.id, [png], lambda: None)

            def device_show(project):
                layers = []
                for index, device in enumerate(
                    ("browser", "laptop", "phone", "tablet", "window")
                ):
                    layers.append(
                        Layer(
                            name=device.title(),
                            kind="device",
                            device=device,
                            asset_id=screenshot.id,
                            transform=Transform(
                                x=20 + index % 3 * 30,
                                y=44 if index < 3 else 78,
                                width=28,
                                height=34,
                            ),
                            perspective=(index - 2) * 5,
                            keyframes=(
                                Keyframe(property="opacity", offset_us=0, value=0),
                                Keyframe(
                                    property="opacity",
                                    offset_us=500_000 + index * 130_000,
                                    value=1,
                                ),
                            ),
                        )
                    )
                layers.append(
                    Layer(
                        kind="text",
                        text="Designed for every screen",
                        font_size=52,
                        transform=Transform(y=14, width=95, height=20),
                    )
                )
                scene = Scene(
                    name="Five mockups",
                    width=480,
                    height=270,
                    duration_us=6_000_000,
                    layers=tuple(layers),
                    background=Background(brand_gradient="secondary"),
                )
                return project.timeline.model_copy(update={"scenes": (scene,)})

            devices = change(devices, device_show)
            export(devices, "03-device-showcase")

        if args.limit == 3:
            return
        if not completed("04-saas-launch"):
            launch = projects.create("Fieldnotes SaaS launch", settings)
            (launch_screen,) = projects.import_generated(launch.id, [png], lambda: None)
            launch_options = TemplateOptions(
                title="Introducing Fieldnotes",
                subtitle="Collect ideas. Plan the work.",
                detail="Make your first plan",
                duration_us=4_500_000,
                assets=(launch_screen.id,),
            )
            launch = change(
                launch,
                lambda project: edit_scenes(
                    project,
                    ApplySkill(
                        operation="skill",
                        skill="saas-product-launch",
                        options=launch_options,
                    ),
                ),
            )
            export(launch, "04-saas-launch", "multi_scene_storyboard")

        if args.limit == 4 or (
            completed("05-seven-engines")
            and "audio_sync" in verification["05-seven-engines"]
        ):
            return
        complete = projects.create("All seven editing engines", settings)
        footage, audio = projects.import_generated(
            complete.id, [video, tone], lambda: None
        )

        def all_engines(project):
            timeline = apply_cut(
                project, AddClip(asset_id=footage.id, source_end_us=4_000_000)
            )
            clip = timeline.tracks[0].clips[0]
            timeline = apply_cut(
                project.model_copy(update={"timeline": timeline}),
                TrimClip(
                    clip_id=clip.id, source_start_us=400_000, source_end_us=3_400_000
                ),
            )
            camera = CameraEffect(
                clip_id=clip.id,
                start_us=400_000,
                end_us=3_400_000,
                framing="manual",
                keyframes=(
                    CameraKeyframe(offset_us=0),
                    CameraKeyframe(offset_us=3_000_000, zoom=1.25, x=0.55),
                ),
            )
            grade = VisualSettings(
                grades=(
                    Grade(
                        clip_id=clip.id,
                        controls=ColorControls(saturation=-0.35, contrast=0.28),
                    ),
                )
            )
            caption = TextElement(
                asset_id=footage.id,
                text="Original synthetic footage",
                start_us=400_000,
                end_us=3_250_000,
                style=TextStyle(font_size=41),
            )
            motion = make_preset(
                "minimal_lower_third",
                100_000,
                2_800_000,
                text="Fieldnotes Studio",
                transform=Transform(x=8, y=72, width=52, height=16, anchor_x=0),
            )
            timeline = timeline.model_copy(
                update={
                    "camera": (camera,),
                    "visual": grade,
                    "text": (caption,),
                    "motion": (motion,),
                }
            )
            timeline = edit_scenes(
                project.model_copy(update={"timeline": timeline}),
                ApplyTemplate(
                    operation="template",
                    template="call-to-action",
                    options=TemplateOptions(
                        title="Make your next plan",
                        subtitle="Take your ideas further",
                        detail="Open Fieldnotes",
                        duration_us=4_000_000,
                    ),
                ),
            )
            scene = timeline.scenes[0].model_copy(
                update={"transition": SceneTransition(kind="fade")}
            )
            music = AudioMix(
                tracks=(
                    AudioTrack(
                        name="Studio tone",
                        role="music",
                        clips=(
                            AudioClip(
                                asset_id=audio.id,
                                source_end_us=5_800_000,
                                timeline_start_us=1_200_000,
                                fade_in_us=250_000,
                                fade_out_us=350_000,
                            ),
                        ),
                    ),
                )
            )
            return timeline.model_copy(update={"scenes": (scene,), "audio": music})

        complete = change(complete, all_engines)
        seven = export(complete, "05-seven-engines", "combined_seven_engine_export")
        samples = run(
            ffmpeg, "-i", seven, "-vn", "-ac", 1, "-ar", 8000, "-f", "s16le", "-"
        )
        from array import array

        signal = array("h", samples)
        assert max(abs(sample) for sample in signal[:8000]) < 15
        assert max(abs(sample) for sample in signal[11_200:13_600]) > 35
        onset = next(
            position / 8000
            for position in range(0, len(signal) - 160, 160)
            if max(abs(sample) for sample in signal[position : position + 160]) > 30
        )
        assert 1.2 <= onset <= 1.4
        verification["05-seven-engines"]["audio_sync"] = {
            "scheduled_start_s": 1.2,
            "first_detectable_tone_s": onset,
            "detection_window_ms": 20,
            "peak_threshold_s16": 30,
        }
        (output / "verification.json").write_text(
            json.dumps({"benchmarks": report, "videos": verification}, indent=2)
        )


if __name__ == "__main__":
    main()
