"""Generate synthetic clipping projects, benchmark them and verify local exports."""

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from array import array
from contextlib import contextmanager
from hashlib import file_digest
from math import sin
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from reelio_core.models import ProjectSettings, TimedText
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs
from reelio_render.scene_demo import timed

from .analysis import AnalysisJobs, assets_for, store_input
from .batches import BatchExports
from .candidates import generate_candidates, mutate
from .models import (
    AnalysisRequest,
    BatchRequest,
    CandidateRequest,
    ChatEvent,
    ChatInput,
    ExportItem,
    NewCandidate,
    Output,
    Produce,
    Style,
    TranscriptInput,
)
from .production import produce
from .repository import Repository

FFMPEG = os.environ.get("REELIO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("REELIO_FFPROBE", "ffprobe")
ROOT = Path(__file__).resolve().parents[2]

PODCAST = [
    [
        "Why does a team need a buffer between meetings?",
        "Because a buffer gives people time to finish a thought and record the next decision.",
        "Start with five minutes and protect that space from new appointments.",
    ],
    [
        "What makes a useful meeting agenda?",
        "A good agenda names the decision before anybody joins the call.",
        "Write the question at the top and put background information beneath it.",
    ],
    [
        "How can we make a handoff easier?",
        "Give the next person one document with the goal, the latest result, and the open question.",
        "Finish by naming the next owner, so the team knows where to follow up.",
    ],
]
EDUCATION = [
    [
        "Why does a shadow move during the day?",
        "Earth rotates, so the apparent direction of sunlight changes.",
        "The shadow moves as the light reaches the object from a new angle.",
    ],
    [
        "What makes a fair test?",
        "Change one variable while keeping the others the same.",
        "Then compare the results so the change is easier to interpret.",
    ],
    [
        "How does a scale drawing work?",
        "Every length changes by the same ratio.",
        "Double one side and you must double the other sides too.",
    ],
]


def ffmpeg(*args, capture=False):
    return subprocess.run(
        [
            FFMPEG,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-filter_threads",
            "1",
            *map(str, args),
        ],
        check=True,
        timeout=300,
        capture_output=capture,
    ).stdout


def probe(path):
    return json.loads(
        subprocess.check_output(
            [
                FFPROBE,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                path,
            ],
            timeout=20,
        )
    )


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def await_status(action, timeout=900):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        item = action()
        if item is not None:
            return item
        sleep(0.15)
    raise TimeoutError("The demo job did not finish within its measurement window.")


def narration(groups, path, work):
    cues = []
    pieces = []
    topic_ranges = []
    cursor = 0
    gap = work / "gap.wav"
    ffmpeg("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "1.00", gap)
    for topic, lines in enumerate(groups):
        begin = cursor
        for index, line in enumerate(lines):
            text = work / "line.txt"
            text.write_text(line)
            dest = work / f"line-{topic}-{index}.wav"
            ffmpeg(
                "-f",
                "lavfi",
                "-i",
                f"flite=textfile={text}:voice=slt",
                "-ar",
                16000,
                dest,
            )
            duration = round(float(probe(dest)["format"]["duration"]) * 1e6)
            cues.append(TimedText(text=line, start_us=cursor, end_us=cursor + duration))
            pieces.append(dest)
            cursor += duration
        topic_ranges.append((begin, cursor))
        pieces.append(gap)
        cursor += 1_000_000
    manifest = work / "speech.ffconcat"
    manifest.write_text(
        "ffconcat version 1.0\n" + "".join(f"file '{item.name}'\n" for item in pieces)
    )
    ffmpeg("-f", "concat", "-safe", 1, "-i", manifest, "-c:a", "pcm_s16le", path)
    return cues, topic_ranges


def studio(audio, video, educational):
    shade = "1A2C3D" if educational else "251F3A"
    heading = "OPEN LESSONS" if educational else "WORKING NOTES"
    subtitle = (
        "Three small science experiments"
        if educational
        else "Small changes for better meetings"
    )
    # Original geometric title cards supply a visible center target over the recording.
    graphics = (
        f"drawbox=x=240:y=26:w=160:h=310:color=0x{shade}:t=fill,"
        "drawbox=x=270:y=64:w=100:h=5:color=0xA6EBCD:t=fill,"
        f"drawtext=font=DejaVu Sans:text='{heading}':x=(w-tw)/2:y=108:fontsize=16:fontcolor=white,"
        f"drawtext=font=DejaVu Sans:text='{subtitle}':x=(w-tw)/2:y=147:fontsize=10:fontcolor=0xC9DCE9,"
        "drawbox=x=310:y=228:w=20:h=20:color=0xF2BF79:t=fill"
    )
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=0x101421:s=640x360:r=30",
        "-i",
        audio,
        "-vf",
        graphics,
        "-shortest",
        "-c:v",
        "libx264",
        "-threads",
        1,
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        video,
    )


def gameplay(path):
    """Render an original synthetic obstacle course from reproducible game state."""
    width, height, fps = 320, 180, 6
    palettes = ((18, 27, 43), (38, 24, 48), (9, 39, 44), (42, 32, 23))
    with tempfile.TemporaryDirectory(prefix="reelio-orbit-run-") as directory:
        frames = Path(directory) / "frames.rgb"
        with frames.open("wb") as stream:
            for index in range(48 * fps):
                time = index / fps
                sector = int(time // 8)
                background = palettes[sector % len(palettes)]
                frame = bytearray(bytes(background) * (width * height))

                def rect(x, y, w, h, colour):
                    left, right = max(0, x), min(x + w, width)
                    if right <= left:
                        return
                    pixels = bytes(colour) * (right - left)
                    for line in range(max(0, y), min(y + h, height)):
                        offset = 3 * (line * width + left)
                        frame[offset : offset + len(pixels)] = pixels

                # Three lanes, scrolling track markers and a player cursor.
                for lane in (88, 140, 192, 244):
                    rect(lane, 32, 1, 148, (61, 73, 99))
                for marker in range(9):
                    y = 32 + (marker * 18 + int(time * 38)) % 150
                    rect(77, y, 8, 1, (96, 120, 157))
                    rect(248, y, 8, 1, (96, 120, 157))
                for obstacle in range(7):
                    lane = (obstacle * 7 + sector) % 3
                    x = 100 + lane * 52
                    y = 31 + (int(time * (42 + obstacle * 4)) + obstacle * 27) % 155
                    size = 12 + obstacle % 3 * 5
                    rect(x, y, size, size, (231, 119, 131))
                    rect(x + 2, y + 2, size - 4, 2, (255, 178, 163))
                x = 152 + round(44 * sin(time * 2.5) + 10 * sin(time * 5.6))
                rect(x - 3, 155, 18, 8, (38, 120, 151))
                rect(x, 146, 12, 12, (153, 240, 201))
                rect(x + 4, 141, 4, 6, (206, 253, 227))
                rect(0, 0, 320, 28, (13, 18, 31))
                rect(248, 13, 56, 3, (52, 65, 94))
                rect(248, 13, int(time * 7) % 57, 3, (251, 191, 98))
                stream.write(frame)
        ffmpeg(
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{width}x{height}",
            "-framerate",
            fps,
            "-i",
            frames,
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=550:sample_rate=16000:duration=48",
            "-vf",
            "drawtext=font=DejaVu Sans:text='ORBIT RUN':x=14:y=9:fontsize=12:fontcolor=white",
            "-af",
            "volume='if(lt(mod(t,12),3),6,0.65)':eval=frame",
            "-c:v",
            "libx264",
            "-threads",
            1,
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "40k",
            path,
        )


@contextmanager
def local_api(root):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "reelio_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT / "backend",
            env=os.environ | {"REELIO_PROJECTS_DIR": str(root)},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = monotonic() + 10
            while monotonic() < deadline:
                try:
                    if httpx.get(
                        origin + "/api/health", timeout=0.5, trust_env=False
                    ).is_success:
                        break
                except httpx.RequestError:
                    pass
                sleep(0.15)
            else:
                log.seek(0)
                raise RuntimeError(log.read().decode(errors="replace"))
            yield origin
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


async def agent_demo(origin, project, job):
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "reelio_mcp", "--api-url", origin],
        cwd=ROOT / "backend",
    )
    async with (
        stdio_client(parameters) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        initialized = await session.initialize()
        assert initialized.serverInfo.name == "Reelio"

        async def call(tool, **args):
            result = await session.call_tool(
                tool, {"project_id": str(project), "analysis_id": str(job), **args}
            )
            if result.isError:
                raise RuntimeError(str(result.content))
            return result.structuredContent

        hits = await call("search_transcript", query="variable", limit=3)
        page = await call("list_clip_candidates", limit=10)
        assert hits["items"] and page["items"]
        winner = min(
            page["items"],
            key=lambda item: abs(
                item["start_us"] - hits["items"][0]["cue"]["start_us"]
            ),
        )
        ranking = await call(
            "rank_clip_candidates",
            recommendations={
                "revision": page["revision"],
                "recommendations": [
                    {
                        "id": winner["id"],
                        "recommendation": {
                            "source": "external_agent",
                            "rank": 1,
                            "title": "Change one variable",
                            "hook": "What makes a fair test?",
                            "notes": "Scripted review of the transcript search result.",
                            "style": "educational-short",
                        },
                    }
                ],
            },
        )
        selection = await call(
            "select_clip_candidates",
            selection={"revision": ranking["revision"], "ids": [winner["id"]]},
        )
        return {
            "client": "MCP Python SDK stdio, scripted editorial selection",
            "candidate_id": winner["id"],
            "revision": selection["revision"],
            "transcript_matches": len(hits["items"]),
        }


class Demo:
    def __init__(self, output):
        self.output = output
        output.mkdir(parents=True, exist_ok=True)
        self.file = output / "verification.json"
        self.data = (
            json.loads(self.file.read_text())
            if self.file.exists()
            else {
                "benchmarks": {},
                "analysis": {},
                "videos": {},
                "sources": {},
            }
        )
        self.store = ProjectStore(output / "projects", FFPROBE)
        self.jobs = AnalysisJobs(
            FFMPEG, Path(ROOT, os.environ.get("REELIO_WHISPER_CACHE", "data/whisper"))
        )
        self.exports = ExportJobs(FFMPEG)
        self.batches = BatchExports()

    def save(self):
        self.file.write_text(json.dumps(self.data, indent=2))

    def create(self, key, filename):
        project = self.store.create(key.title() + " recording", ProjectSettings())
        (asset,) = self.store.import_generated(project.id, [filename], lambda: None)
        path = self.store.media_path(project.id, asset.id)
        self.data["sources"][key] = {
            "project_id": str(project.id),
            "asset_id": str(asset.id),
            "duration_s": asset.duration_us / 1e6,
            "bytes": path.stat().st_size,
            "sha256": sha(path),
        }
        self.save()
        return project.id, asset

    def load(self, key):
        data = self.data["sources"][key]
        project, asset_id = UUID(data["project_id"]), UUID(data["asset_id"])
        return project, next(
            item for item in self.store.load(project).assets if item.id == asset_id
        )

    def analyze(self, key, project_id, asset, speech, content="podcast"):
        repo = Repository(self.store, project_id)
        settings = AnalysisRequest(
            asset_ids=(asset.id,), speech=speech, content=content, request_id=uuid4()
        )

        def run():
            started = self.jobs.start(self.store, project_id, settings)

            def status():
                item = self.jobs.status(repo, started.id)
                if item.status == "failed":
                    raise RuntimeError(item.error)
                if item.status == "succeeded":
                    return item

            return await_status(status)

        result = timed(key + "_analysis", run, self.data["benchmarks"])
        cached = timed(
            key + "_cache",
            lambda: self.jobs.start(self.store, project_id, settings),
            self.data["benchmarks"],
        )
        assert cached.id == result.id and cached.status == "succeeded"
        self.data["analysis"][key] = {
            "id": str(result.id),
            "duration_s": result.duration_us / 1e6,
            "chunks": result.completed_chunks,
            "speech": speech,
            "transcription_s": result.transcription_s,
            "analysis_db_bytes": repo.path.stat().st_size,
            "cache_same_job": True,
        }
        self.save()
        return repo, result.id

    def long(self, key, minutes):
        if key in self.data["analysis"]:
            return
        with tempfile.TemporaryDirectory(prefix="reelio-long-fixture-") as directory:
            work = Path(directory)
            motif = work / "motif.mp4"
            gameplay(motif)
            extended = work / f"{key}.mp4"
            ffmpeg(
                "-stream_loop",
                -1,
                "-i",
                motif,
                "-t",
                minutes * 60,
                "-c",
                "copy",
                extended,
            )
            project, asset = timed(
                key + "_ingest",
                lambda: self.create(key, extended),
                self.data["benchmarks"],
            )
            self.analyze(key, project, asset, "none", "gaming")

    def prepare(self, key):
        if key in self.data["analysis"]:
            return
        with tempfile.TemporaryDirectory(prefix="reelio-short-fixture-") as folder:
            work = Path(folder)
            path = work / f"{key}.mp4"
            groups = None
            if key == "gameplay":
                gameplay(path)
            else:
                groups = PODCAST if key == "podcast" else EDUCATION
                audio = work / "speech.wav"
                # Two passes through the generated podcast exercise multiple ASR chunks.
                cues, ranges = narration(
                    groups * (3 if key == "podcast" else 1), audio, work
                )
                studio(audio, path, key == "education")
            project, asset = self.create(key, path)
            repo = Repository(self.store, project)
            if key == "education":
                store_input(
                    repo, asset, TranscriptInput(asset_id=asset.id, cues=tuple(cues))
                )
            if key == "gameplay":
                store_input(
                    repo,
                    asset,
                    ChatInput(
                        asset_id=asset.id,
                        events=(ChatEvent(time_us=14_000_000, count=24),),
                    ),
                )
            speech = (
                "local"
                if key == "podcast"
                else "provided"
                if key == "education"
                else "none"
            )
            content = {
                "podcast": "podcast",
                "education": "education",
                "gameplay": "gaming",
            }[key]
            repo, analysis = self.analyze(key, project, asset, speech, content)
            from .models import SegmentMark

            options = CandidateRequest(
                revision=0,
                duration_us=10_000_000,
                limit=24,
                topics={
                    "podcast": ("buffer", "agenda", "handoff"),
                    "education": ("shadow", "variable", "ratio"),
                    "gameplay": (),
                }[key],
                marks=tuple(
                    SegmentMark(asset_id=asset.id, time_us=start + 3_000_000)
                    for start, _ in (ranges[:3] if groups else ())
                ),
            )
            assets = assets_for(self.store, project, repo.request(analysis))
            page = generate_candidates(repo, analysis, assets, options)
            chosen = []
            if groups:
                for left, right in ranges[:3]:
                    candidates = [
                        item
                        for item in page.items
                        if left - 500_000 <= item.start_us < right - 1_000_000
                        and item.end_us <= right + 2_000_000
                    ]
                    if not candidates:
                        page = mutate(
                            repo,
                            analysis,
                            assets,
                            NewCandidate(
                                asset_id=asset.id,
                                start_us=left,
                                end_us=right,
                                revision=page.revision,
                            ),
                        )
                        chosen.append(page.items[-1].id)
                    else:
                        chosen.append(candidates[0].id)
            else:
                chosen = [page.items[0].id]
            self.data["analysis"][key]["selection"] = [str(item) for item in chosen]
            self.data["analysis"][key]["examples"] = [
                {
                    "id": str(item.id),
                    "start_us": item.start_us,
                    "end_us": item.end_us,
                    "score": item.score,
                    "components": item.components,
                    "reasons": item.explanations,
                    "origin": item.origin,
                    "excerpt": item.excerpt,
                }
                for item in page.items
                if item.id in chosen
            ]
            self.save()

    def short_batch(self, key):
        if any(name.startswith(key + "-") for name in self.data["videos"]):
            return
        project, asset = self.load(key)
        repo = Repository(self.store, project)
        report = self.data["analysis"][key]
        job_id = UUID(report["id"])
        if key == "education" and "mcp" not in self.data:
            with local_api(self.store.root) as origin:
                self.data["mcp"] = asyncio.run(agent_demo(origin, project, job_id))
            self.save()
        chosen = list(dict.fromkeys(UUID(item) for item in report["selection"]))
        if key == "education":
            agent_choice = UUID(self.data["mcp"]["candidate_id"])
            chosen = list(dict.fromkeys([agent_choice, *chosen]))[:2]
        selections = [(item, repo.candidate_page(job_id).revision) for item in chosen]
        shorts = []
        candidates = {item.id: item for item in repo.candidate_page(job_id).items}
        for index, (identifier, revision) in enumerate(selections):
            label = f"{key}-{index + 1}"
            style = Style(
                name="Demo podcast", captions="keyword_highlight", motion_intensity=0
            )
            if key == "education":
                style = Style(
                    name="Demo lesson",
                    captions="bold",
                    camera="fit",
                    grade="natural",
                    closing=index == 1,
                    motion_intensity=0.2 if index == 1 else 0.0,
                )
            if key == "gameplay":
                style = Style(
                    name="Demo gameplay",
                    camera="fit",
                    captions=None,
                    cut="off",
                    normalize=False,
                    sound_effects=True,
                    grade="clean-product",
                    motion_intensity=0.15,
                )
            result = produce(
                self.store,
                repo,
                job_id,
                Produce(
                    revision=revision,
                    candidate_ids=(identifier,),
                    style=style,
                    hook="Look for a change" if key == "gameplay" else "",
                    output=Output(
                        width=1080 if key == "podcast" and index == 0 else 360,
                        fps=30,
                        thumbnail=index == 0,
                    ),
                ),
            )
            item = result.items[0]
            if item.error:
                raise RuntimeError(item.error)
            shorts.append((label, item.short, candidates[identifier]))
        request = BatchRequest(
            items=tuple(
                ExportItem(
                    project_id=short.project_id, revision=short.revision, name=label
                )
                for label, short, _ in shorts
            )
        )

        def run():
            batch = self.batches.start(self.store, repo, self.exports, request)

            def complete():
                current = self.batches.get(self.store, repo, batch.id)
                issues = [item for item in current.items if item.status == "failed"]
                if issues:
                    raise RuntimeError(issues[0].error)
                return (
                    current
                    if all(item.status == "succeeded" for item in current.items)
                    else None
                )

            return await_status(complete)

        batch = timed(key + "_batch_render", run, self.data["benchmarks"])
        for label, short, candidate in shorts:
            item = next(
                item for item in batch.items if item.project_id == short.project_id
            )
            rendered, _ = self.batches.video(
                self.store, repo, batch.id, item.project_id
            )
            path = self.output / f"{label}.mp4"
            shutil.copyfile(rendered, path)
            if item.thumbnail_url:
                shutil.copyfile(
                    rendered.with_suffix(".jpg"), self.output / f"{label}-thumbnail.jpg"
                )
            project_copy = self.store.load(short.project_id)
            before = self.store.media_path(project, asset.id)
            after = self.store.media_path(short.project_id, asset.id)
            assert (
                before.stat().st_ino == after.stat().st_ino
                and sha(after) == self.data["sources"][key]["sha256"]
            )
            streams = probe(path)["streams"]
            video, audio = streams
            span = float(video["duration"])
            assert (
                video["width"] == short.output.width
                and video["height"] == short.output.height
            )
            assert video["avg_frame_rate"] == "30/1"
            assert abs(float(audio["duration"]) - span) < 0.06
            assert int(video["nb_frames"]) == round(span * 30)
            assert all(
                candidate.start_us
                <= clip.source_start_us
                < clip.source_end_us
                <= candidate.end_us
                for track in project_copy.timeline.tracks
                for clip in track.clips
            )
            from reelio_core.typography import resolve_text

            captions = resolve_text(project_copy.timeline)
            if key != "gameplay":
                assert captions and captions[-1].end_us <= round(span * 1e6) + 35_000
            picture_at = (
                captions[0].start_us / 1e6 + 0.12 if captions else min(span / 2, 2)
            )
            ffmpeg(
                "-ss",
                max(0, picture_at),
                "-i",
                path,
                "-frames:v",
                1,
                "-update",
                1,
                "-threads",
                1,
                self.output / f"{label}-frame.png",
            )
            sample = array(
                "h",
                ffmpeg(
                    "-i",
                    path,
                    "-vn",
                    "-ac",
                    1,
                    "-ar",
                    8000,
                    "-f",
                    "s16le",
                    "-",
                    capture=True,
                ),
            )
            assert max(abs(item) for item in sample) > 100
            self.data["videos"][label] = {
                "short_id": str(short.project_id),
                "candidate_id": str(candidate.id),
                "batch": str(batch.id),
                "size": [video["width"], video["height"]],
                "duration_s": span,
                "audio_s": float(audio["duration"]),
                "frames": int(video["nb_frames"]),
                "captions": len(captions),
                "caption_first_s": captions[0].start_us / 1e6 if captions else None,
                "audio_peak": max(abs(item) for item in sample),
                "source_hash_verified": True,
                "shared_inode": True,
            }
        self.save()

    def verify_media(self):
        from math import sqrt

        for name, item in self.data["videos"].items():
            output = self.output / f"{name}.mp4"
            short = self.store.load(UUID(item["short_id"]))
            stream = next(track for track in short.timeline.tracks if track.clips)
            clip = stream.clips[0]
            origin = self.store.media_path(short.id, clip.asset_id)
            item["export_bytes"] = output.stat().st_size
            if name.startswith("gameplay"):
                continue
            rate = 8000
            source_at = clip.source_start_us / 1e6 + 0.55
            output_at = clip.timeline_start_us / 1e6 + 0.65

            def audio(path, at, duration):
                return array(
                    "h",
                    ffmpeg(
                        "-ss",
                        at,
                        "-i",
                        path,
                        "-vn",
                        "-t",
                        duration,
                        "-ar",
                        rate,
                        "-ac",
                        1,
                        "-f",
                        "s16le",
                        "-",
                        capture=True,
                    ),
                )

            source = audio(origin, source_at, 0.95)
            actual = audio(output, output_at, 0.70)
            reference_energy = sqrt(sum(sample * sample for sample in actual))

            def correlation(index):
                comparison = source[index : index + len(actual)]
                energy = sqrt(sum(sample * sample for sample in comparison))
                return sum(a * b for a, b in zip(actual, comparison)) / max(
                    1, reference_energy * energy
                )

            if len(source) < len(actual) or not reference_energy:
                raise RuntimeError(
                    f"Audio synchronization sample unavailable for {name}."
                )
            best = max(range(0, len(source) - len(actual) + 1, 4), key=correlation)
            lag_ms = round((best / rate - 0.1) * 1000, 1)
            coefficient = round(correlation(best), 3)
            if abs(lag_ms) > 40 or coefficient < 0.5:
                raise RuntimeError(
                    f"Audio alignment mismatch for {name}: {lag_ms} ms ({coefficient})."
                )
            item["waveform_alignment"] = {"lag_ms": lag_ms, "correlation": coefficient}
            if name.startswith("podcast"):
                width, height = item["size"]
                rgb = tuple(
                    ffmpeg(
                        "-i",
                        self.output / f"{name}-frame.png",
                        "-frames:v",
                        1,
                        "-vf",
                        f"format=rgb24,crop=1:1:{width // 2}:{round(height * 0.661)}",
                        "-threads",
                        1,
                        "-f",
                        "rawvideo",
                        "-",
                        capture=True,
                    )
                )
                if not (rgb[0] > 175 and rgb[1] > 130 and rgb[2] < 145):
                    raise RuntimeError(
                        f"The central framing landmark is missing in {name}: {rgb}."
                    )
                item["framing_landmark_rgb"] = rgb
            print(
                name,
                item.get("waveform_alignment"),
                item.get("framing_landmark_rgb"),
                flush=True,
            )
        self.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--part",
        required=True,
        choices=(
            "podcast",
            "education",
            "gameplay",
            "long30",
            "long60",
            "export-podcast",
            "export-education",
            "export-gameplay",
            "verify",
        ),
    )
    args = parser.parse_args()
    demo = Demo(args.output.resolve())
    try:
        if args.part == "verify":
            demo.verify_media()
        elif args.part.startswith("long"):
            demo.long(args.part, int(args.part[4:]))
        elif args.part.startswith("export-"):
            demo.short_batch(args.part.removeprefix("export-"))
        else:
            demo.prepare(args.part)
    finally:
        demo.jobs.shutdown()
        demo.batches.shutdown()
        demo.exports.shutdown()


if __name__ == "__main__":
    main()
