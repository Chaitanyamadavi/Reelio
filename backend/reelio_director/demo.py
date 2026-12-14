"""Reproduce the Phase 11 fixtures and verification report using local media."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from reelio_clipping.demo import (
    ROOT,
    await_status,
    ffmpeg,
    local_api,
    narration,
    probe,
    sha,
    studio,
)
from reelio_core.errors import InvalidEdit
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore, write_document
from reelio_core.typography import resolve_text
from reelio_render.scene_demo import website
from reelio_transcribe.models import Transcript, TranscriptSegment

CONSENT = {
    "X-Reelio-Director-Consent": "user-approved",
    "Sec-Fetch-Site": "same-origin",
}
LANDSCAPE = {"aspect": "16:9", "resolution": {"width": 1920, "height": 1080}}
PORTRAIT = {"aspect": "9:16", "resolution": {"width": 1080, "height": 1920}}


class Demo:
    def __init__(self, output, origin):
        self.output = output
        self.origin = origin
        self.store = ProjectStore(output / "projects")
        self.http = httpx.Client(base_url=origin, trust_env=False, timeout=30)
        self.metrics = output / "verification.json"

    def request(self, method, path, **kwargs):
        response = self.http.request(method, f"/api{path}", **kwargs)
        if not response.is_success:
            raise RuntimeError(
                f"{method} {path} returned {response.status_code}: {response.text}"
            )
        return response.json()

    def project(self, name, *paths):
        project = self.store.create(name, ProjectSettings())
        assets = self.store.import_generated(project.id, paths, lambda: None)
        return str(project.id), [str(item.id) for item in assets]

    def record(self, name, payload):
        data = json.loads(self.metrics.read_text()) if self.metrics.exists() else {}
        data[name] = payload
        self.metrics.write_text(json.dumps(data, indent=2) + "\n")

    def approval(self, root, stage):
        route = f"{root}/stages/{stage}"
        grant = self.request(
            "POST", f"{route}/grant", headers=CONSENT | {"Origin": self.origin}
        )
        self.request("POST", f"{route}/approve", json=grant)

    def save(self, root, render, name):
        path = f"{root}/renders/{render['id']}"
        report = self.request("GET", f"{path}/report")
        video = self.http.get(f"/api{path}/content")
        video.raise_for_status()
        video_path = self.output / f"{name}.mp4"
        video_path.write_bytes(video.content)
        for item in report["frames_available"][::2]:
            frame = self.http.get(f"/api{path}/frames/{item['index']}")
            frame.raise_for_status()
            (self.output / f"{name}-{item['index']}.jpg").write_bytes(frame.content)
        encoded = next(
            item
            for item in probe(video_path)["streams"]
            if item["codec_type"] == "video"
        )
        assert int(encoded["nb_frames"]) == report["frames"]
        assert encoded["avg_frame_rate"] == "30/1"
        assert (
            report["audio_offset_us"] == 0
            and abs(report["audio_duration_us"] - report["duration_us"]) < 60_000
        )
        assert report["black_frames"] == 0 and report["clipped_samples"] == 0
        return report

    async def style(self):
        source = self.output / "study-source.mp4"
        reference = self.output / "study-reference.mp4"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=480:sample_rate=48000:duration=5",
            "-c:v",
            "libx264",
            "-threads",
            1,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            source,
        )
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=0xE7C18C:s=320x180:r=30:d=0.333333",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x163843:s=320x180:r=30:d=0.666667",
            "-f",
            "lavfi",
            "-i",
            "color=c=0xE7C18C:s=320x180:r=30:d=0.666667",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=2.333333",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=360:sample_rate=48000:duration=4",
            "-filter_complex_threads",
            1,
            "-filter_complex",
            "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "4:a",
            "-c:v",
            "libx264",
            "-threads",
            1,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            reference,
        )
        project, (asset, reference_asset) = self.project(
            "Reference style and creative revision", source, reference
        )
        paths = (
            source,
            reference,
            self.store.media_path(uuid(project), uuid(asset)),
            self.store.media_path(uuid(project), uuid(reference_asset)),
        )
        hashes = [sha(item) for item in paths]
        transcript = Transcript(
            id=uuid4(),
            asset_id=uuid(asset),
            model="tiny",
            language="en",
            duration_us=5_000_000,
            segments=(
                TranscriptSegment(
                    text="A study in colour and motion",
                    start_us=350_000,
                    end_us=2_250_000,
                ),
                TranscriptSegment(
                    text="Observe the changing test pattern",
                    start_us=2_400_000,
                    end_us=3_850_000,
                ),
            ),
        )
        directory = self.store.transcripts_directory(uuid(project))
        directory.mkdir(exist_ok=True)
        write_document(transcript, directory / f"{transcript.id}.json")
        par = StdioServerParameters(
            command=sys.executable,
            cwd=ROOT / "backend",
            args=["-m", "reelio_mcp", "--api-url", self.origin],
        )
        calls = []
        started = monotonic()
        async with (
            stdio_client(par) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()

            async def call(tool, **arguments):
                calls.append(tool)
                response = await client.call_tool(tool, arguments)
                if response.isError:
                    raise RuntimeError(response.content[0].text)
                return response.structuredContent.get(
                    "result", response.structuredContent
                )

            async def poll(tool, updates, **arguments):
                deadline = monotonic() + 70
                while True:
                    result = await call(tool, **arguments)
                    if result["status"] not in updates:
                        return result
                    if monotonic() >= deadline:
                        raise RuntimeError(result)
                    await asyncio.sleep(0.75)

            assert (await call("check_reelio_connection"))["status"] == "ok"
            measured = await call(
                "analyze_reference_style",
                project_id=project,
                reference={"asset_id": reference_asset, "sample_us": 4_000_000},
            )
            measured = await poll(
                "get_reference_analysis",
                {"queued", "running"},
                project_id=project,
                reference_id=measured["id"],
            )
            assert measured["metrics"]["median_shot_us"]
            assert (
                measured["metrics"]["median_shot_us"]
                < measured["metrics"]["average_shot_us"]
            )
            cache_start = monotonic()
            cached = await call(
                "analyze_reference_style",
                project_id=project,
                reference={"asset_id": reference_asset, "sample_us": 4_000_000},
            )
            cache_s = monotonic() - cache_start
            assert cached["cached"]
            profile_start = monotonic()
            profile = await call(
                "create_style_profile",
                source={
                    "project_id": project,
                    "reference_id": measured["id"],
                    "name": "Study colour and cadence",
                },
            )
            profile_s = monotonic() - profile_start
            session = await call(
                "create_director_session",
                project_id=project,
                brief={
                    "objective": "Create a four-second colour and motion study",
                    "sources": [asset],
                    "references": [reference_asset],
                    "duration_us": 4_000_000,
                    "format": LANDSCAPE,
                },
            )
            args = {"project_id": project, "session_id": session["id"]}
            root = f"/projects/{project}/director/sessions/{session['id']}"
            context = await call("get_project_context", **args, limit=2)
            response = await call(
                "create_editing_plan",
                **args,
                request={
                    "revision": session["revision"],
                    "recipe": {
                        "workflow": "reference-guided",
                        "profile_id": profile["id"],
                        "transcript_id": str(transcript.id),
                    },
                },
            )
            plan = response["versions"][-1]["plan"]
            dry = await call("dry_run_editing_plan", **args, request={"plan": plan})
            assert dry["valid"] and dry["compatibility"]
            execution = await call("execute_editing_plan", **args, plan_id=plan["id"])
            assert execution["status"] == "approval"
            self.approval(root, plan["stages"][0]["id"])
            await call("resume_editing_plan", **args, plan_id=plan["id"])
            first = await poll("get_plan_status", {"running", "queued"}, **args)
            assert first["status"] == "succeeded", first
            first_report = self.save(
                root, first["renders"][-1], "reference-guided-preview"
            )
            comparison = await call(
                "compare_reference_style", **args, render_id=first["renders"][-1]["id"]
            )
            cue_sizes_before = [
                item.style.font_size
                for item in resolve_text(self.store.load(uuid(project)).timeline)
            ]
            first_render = first["renders"][-1]["id"]
            revised = await call(
                "revise_editing_plan",
                **args,
                revision=first["revision"],
                plan={
                    "project_id": project,
                    "brief": plan["brief"],
                    "target_revision": first["receipts"][0]["revision"],
                    "stages": [
                        {
                            "title": "Resize captions from user feedback",
                            "action": {
                                "kind": "edit",
                                "operations": [
                                    {"kind": "refinement", "caption_size": 34}
                                ],
                            },
                        },
                        {
                            "title": "Inspect revised preview",
                            "action": {"kind": "preview"},
                        },
                        {
                            "title": "Export revised landscape",
                            "action": {"kind": "export"},
                        },
                    ],
                },
                feedback={
                    "text": "Make captions smaller",
                    "category": "captions",
                    "preview_id": first_render,
                },
            )
            second_plan = revised["versions"][-1]["plan"]
            await call("execute_editing_plan", **args, plan_id=second_plan["id"])
            second = await poll("get_plan_status", {"running", "queued"}, **args)
            for _ in second_plan["stages"]:
                if second["status"] != "approval":
                    break
                stage = next(
                    receipt["stage_id"]
                    for receipt in second["receipts"]
                    if receipt["status"] == "waiting"
                )
                self.approval(root, stage)
                await call("resume_editing_plan", **args, plan_id=second_plan["id"])
                second = await poll("get_plan_status", {"running", "queued"}, **args)
        assert second["status"] == "succeeded", second
        revised_preview = self.save(
            root, second["renders"][-2], "reference-guided-revised-preview"
        )
        final = self.save(root, second["renders"][-1], "reference-guided-final")
        captions = resolve_text(self.store.load(uuid(project)).timeline)
        assert final["resolution"] == LANDSCAPE["resolution"]
        assert [(item.start_us, item.end_us) for item in captions] == [
            (350_000, 2_250_000),
            (2_400_000, 3_850_000),
        ]
        assert all(item.style.font_size == 34 for item in captions)
        assert [sha(item) for item in paths] == hashes
        async with (
            stdio_client(par) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            finalized = await call(
                "finalize_director_session", **args, revision=second["revision"]
            )
            assert finalized["status"] == "finalized"
        self.record(
            "reference_and_refinement",
            {
                "project": project,
                "session": session["id"],
                "reference": measured,
                "cached_lookup_s": cache_s,
                "profile_generation_round_trip_s": profile_s,
                "execution_s": [first["wall_s"], second["wall_s"]],
                "edit_stage_s": [
                    first["receipts"][0]["wall_s"],
                    second["receipts"][0]["wall_s"],
                ],
                "end_to_end_s": monotonic() - started,
                "context_bytes": len(
                    json.dumps(context, separators=(",", ":")).encode()
                ),
                "mcp_calls": calls,
                "source_sha256": hashes,
                "source_hashes_unchanged": True,
                "reports": [first_report, revised_preview, final],
                "comparison": comparison,
                "caption_sizes_before": cue_sizes_before,
                "captions_after": [
                    [item.start_us, item.end_us, item.style.font_size]
                    for item in captions
                ],
            },
        )

    def run_recipe(self, project, brief, recipe):
        root = f"/projects/{project}/director/sessions"
        session = self.request("POST", root, json=brief)
        root += f"/{session['id']}"
        response = self.request(
            "PUT",
            f"{root}/plan",
            json={"revision": session["revision"], "recipe": recipe},
        )
        plan = response["versions"][-1]["plan"]
        dry = self.request("POST", f"{root}/dry-run", json={"plan": plan})
        assert dry["valid"], dry
        self.request("POST", f"{root}/execute", json={"plan_id": plan["id"]})
        result = await_status(
            lambda: completed(self.request("GET", f"{root}/status")), timeout=75
        )
        assert result["status"] == "succeeded", result
        return root, result, plan

    def podcast(self):
        with TemporaryDirectory() as directory:
            location = Path(directory)
            audio = location / "podcast.wav"
            cues, _ = narration(
                [
                    (
                        "Why does a team need a buffer?",
                        "A buffer gives people time to finish a thought.",
                    ),
                    (
                        "A good agenda names the decision.",
                        "Write the question before somebody joins the call.",
                    ),
                ],
                audio,
                location,
            )
            source = self.output / "podcast-source.mp4"
            studio(audio, source, False)
        project, (asset,) = self.project("Podcast Shorts Production", source)
        before = sha(source)
        self.request(
            "PUT",
            f"/projects/{project}/clipping/inputs/transcript",
            json={
                "asset_id": asset,
                "cues": [item.model_dump(mode="json") for item in cues],
            },
        )
        started = monotonic()
        root, result, plan = self.run_recipe(
            project,
            {
                "objective": "Produce two vertical educational podcast clips",
                "content": "podcast",
                "sources": [asset],
                "duration_us": 5_000_000,
                "format": PORTRAIT,
            },
            {
                "workflow": "podcast-shorts",
                "speech": "provided",
                "shorts_count": 2,
                "approvals": False,
                "preview": True,
                "export": True,
            },
        )
        receipts = result["receipts"]
        assert len(receipts[0]["shorts"]) == 2
        reports = [
            self.save(
                root,
                render,
                "podcast-preview" if render["preview"] else "podcast-vertical-final",
            )
            for render in result["renders"]
        ]
        assert reports[-1]["resolution"] == PORTRAIT["resolution"]
        child = self.store.load(uuid(receipts[0]["shorts"][0]["project_id"]))
        captions = resolve_text(child.timeline)
        assert (
            captions
            and max(item.end_us for item in captions)
            <= reports[-1]["duration_us"] + 33_334
        )
        assert (
            before
            == sha(source)
            == sha(self.store.media_path(uuid(project), uuid(asset)))
        )
        self.record(
            "podcast",
            {
                "project": project,
                "end_to_end_s": monotonic() - started,
                "stages": receipts,
                "plan": plan["id"],
                "source_hashes_unchanged": True,
                "sha256": before,
                "reports": reports,
                "captions": [[item.start_us, item.end_us] for item in captions],
            },
        )

    async def benchmark(self):
        source = self.output / "study-source.mp4"
        if not source.exists():
            raise InvalidEdit(
                "Generate the reference fixture with the style demonstration first."
            )
        first, (first_asset,) = self.project(
            "Individual editing tool benchmark", source
        )
        second, (second_asset,) = self.project("Director stage benchmark", source)
        par = StdioServerParameters(
            command=sys.executable,
            cwd=ROOT / "backend",
            args=["-m", "reelio_mcp", "--api-url", self.origin],
        )
        async with (
            stdio_client(par) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            calls = []

            async def call(tool, **arguments):
                calls.append(tool)
                response = await client.call_tool(tool, arguments)
                if response.isError:
                    raise RuntimeError(response.content[0].text)
                return response.structuredContent

            started = monotonic()
            revision = 0
            for index in range(3):
                receipt = await call(
                    "add_clip",
                    project_id=first,
                    revision=revision,
                    asset_id=first_asset,
                    source_start_us=index * 1_000_000,
                    source_end_us=(index + 1) * 1_000_000,
                )
                revision = receipt["revision"]
            receipt = await call(
                "set_output_aspect_ratio",
                project_id=first,
                revision=revision,
                aspect="16:9",
            )
            await call(
                "apply_color_grade",
                project_id=first,
                revision=receipt["revision"],
                controls={"contrast": 0.2},
            )
            conventional = {
                "elapsed_s": monotonic() - started,
                "calls": list(calls),
                "timeline_commits": self.store.project_snapshot(uuid(first)).revision,
            }
            calls.clear()
            started = monotonic()
            brief = {
                "objective": "Cut three shots and grade the timeline",
                "duration_us": 3_000_000,
                "sources": [second_asset],
                "format": LANDSCAPE,
            }
            saved = await call(
                "create_director_session", project_id=second, brief=brief
            )
            args = {"project_id": second, "session_id": saved["id"]}
            edit = [
                {
                    "kind": "cut",
                    "edit": {
                        "operation": "add",
                        "asset_id": second_asset,
                        "source_start_us": i * 1_000_000,
                        "source_end_us": (i + 1) * 1_000_000,
                    },
                }
                for i in range(3)
            ]
            edit.extend(
                (
                    {
                        "kind": "camera",
                        "edit": {"operation": "aspect", "aspect": "16:9"},
                    },
                    {
                        "kind": "visual",
                        "edit": {"operation": "grade", "controls": {"contrast": 0.2}},
                    },
                )
            )
            plan = {
                "project_id": second,
                "target_revision": 0,
                "brief": brief,
                "stages": [
                    {
                        "title": "Cut three shots and grade",
                        "action": {"kind": "edit", "operations": edit},
                    }
                ],
            }
            installed = await call(
                "create_editing_plan", **args, request={"revision": 0, "plan": plan}
            )
            plan = installed["versions"][-1]["plan"]
            assert (await call("dry_run_editing_plan", **args, request={"plan": plan}))[
                "valid"
            ]
            await call("execute_editing_plan", **args, plan_id=plan["id"])
            deadline = monotonic() + 10
            while monotonic() < deadline:
                result = await call("get_plan_status", **args)
                if result["status"] not in {"queued", "running"}:
                    break
                await asyncio.sleep(0.05)
            assert result["status"] == "succeeded", result
            orchestrated = {
                "elapsed_s": monotonic() - started,
                "calls": list(calls),
                "timeline_commits": self.store.project_snapshot(uuid(second)).revision,
                "edit_stage_s": result["receipts"][0]["wall_s"],
            }

        timelines = [self.store.load(uuid(item)).timeline for item in (first, second)]

        def signature(timeline):
            return (
                timeline.output_aspect_ratio,
                timeline.visual.grades[0].controls,
                tuple(
                    (clip.source_start_us, clip.source_end_us, clip.timeline_start_us)
                    for clip in timeline.tracks[0].clips
                ),
            )

        assert signature(timelines[0]) == signature(timelines[1])
        self.record(
            "orchestration_benchmark",
            {
                "individual": conventional,
                "director": orchestrated,
                "equivalent_timeline": True,
            },
        )

    def product(self, url):
        web_format = {"aspect": "16:9", "resolution": {"width": 960, "height": 540}}
        project, _ = self.project("Fieldnotes website product launch")
        prefix = f"/projects/{project}/scenes/capture"
        started = monotonic()
        permit = self.request(
            "POST",
            f"{prefix}/approvals",
            headers={
                "X-Reelio-Capture-Consent": "approved",
                "Origin": self.origin,
                "Sec-Fetch-Site": "same-origin",
            },
            json={
                "url": url,
                "steps": [{"operation": "screenshot"}],
                "viewport": {"preset": "custom", "width": 800, "height": 480},
            },
        )
        capture = self.request("POST", prefix, json=permit | {"kind": "screenshot"})
        capture = await_status(
            lambda: completed(self.request("GET", f"{prefix}/{capture['id']}")),
            timeout=35,
        )
        assert capture["status"] == "succeeded", capture
        (asset,) = capture["assets"]
        source_image = self.store.media_path(uuid(project), uuid(asset))
        before = sha(source_image)
        audio = self.output / "product-bed.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=f=280:d=2.4", "-af", "volume=0.28", audio)
        (music,) = self.store.import_generated(uuid(project), (audio,), lambda: None)
        storyboard = {
            "objective": "Introduce Fieldnotes",
            "target_duration_us": 2_400_000,
            "aspect_ratio": "16:9",
            "scenes": [
                {
                    "template": "browser-walkthrough",
                    "description": "Reveal the approved Fieldnotes fixture",
                    "options": {
                        "title": "The Fieldnotes workspace",
                        "subtitle": "Capture the next decision",
                        "detail": "Review your plan in one place",
                        "assets": [asset],
                        "duration_us": 2_400_000,
                    },
                }
            ],
        }
        root, result, _ = self.run_recipe(
            project,
            {
                "objective": "Introduce the Fieldnotes planning workspace",
                "content": "product",
                "sources": [asset, str(music.id)],
                "duration_us": 2_400_000,
                "format": web_format,
                "brand": {
                    "primary": "#245D57",
                    "accent": "#91DBB0",
                    "background": "#101B28",
                },
            },
            {
                "workflow": "website-product-launch",
                "storyboard": storyboard,
                "music_id": str(music.id),
                "sound_effects": True,
                "preview": False,
                "export": True,
                "approvals": False,
            },
        )
        report = self.save(root, result["renders"][-1], "website-product-final")
        assert report["resolution"] == web_format["resolution"] and before == sha(
            source_image
        )
        self.record(
            "website",
            {
                "project": project,
                "capture": capture,
                "end_to_end_s": monotonic() - started,
                "report": report,
                "capture_sha256": before,
                "source_hashes_unchanged": True,
            },
        )


def completed(result):
    return result if result["status"] not in {"queued", "running"} else None


def uuid(value):
    from uuid import UUID

    return UUID(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workflow", choices=["style", "podcast", "website", "benchmark"]
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "artifacts" / "director-demo"
    )
    options = parser.parse_args()
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if options.workflow == "website":
        with website() as url, local_api(output / "projects") as origin:
            Demo(output, origin).product(url)
    else:
        with local_api(output / "projects") as origin:
            demo = Demo(output, origin)
            if options.workflow == "style":
                asyncio.run(demo.style())
            elif options.workflow == "benchmark":
                asyncio.run(demo.benchmark())
            else:
                demo.podcast()


if __name__ == "__main__":
    main()
