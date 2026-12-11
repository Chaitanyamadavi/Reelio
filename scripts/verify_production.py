"""Render production fixtures with authorized moving footage and original/public-domain narration."""

import argparse
import json
import shutil
from pathlib import Path
from time import monotonic, sleep

from reelio_api.director import director
from reelio_api.scene import captures
from reelio_api.typography import transcriptions
from reelio_clipping.demo import ffmpeg, sha
from reelio_core.capture import CaptureRequest, Screenshot, Viewport
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore
from reelio_core.typography import resolve_text
from reelio_director.models import CreativeBrief, ReferenceRequest
from reelio_director.plans import Plan, Recipe, recipe_plan
from reelio_render.jobs import ExportJobs
from reelio_render.scene_demo import timed, website
from reelio_transcribe.models import TranscriptionOptions


def wait(read, timeout=300):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        status = read()
        if status.status not in {"running", "queued"}:
            if status.status != "succeeded":
                raise RuntimeError(str(status)[:1500])
            return status
        sleep(0.25)
    raise TimeoutError("Verification job exceeded its test deadline.")


class Production:
    def __init__(self, output):
        self.output = output
        output.mkdir(exist_ok=True, parents=True)
        self.store = ProjectStore(output / "projects")
        self.exports = ExportJobs()
        self.metrics = {}
        self.report = output / "production.json"
        self.data = json.loads(self.report.read_text()) if self.report.exists() else {}

    def stats(self, label, function):
        return timed(label, function, self.metrics)

    def run(self, label, project, plan):
        saved = director.create(self.store, project, plan.brief)
        validation = director.validate(self.store, project, plan)
        assert validation.valid, validation
        director.install(self.store, project, saved.id, 0, plan)
        director.start(self.store, project, saved.id, self.exports, plan.id)
        state = self.stats(
            label,
            lambda: wait(
                lambda: director.state(director.load(self.store, project, saved.id))
            ),
        )
        outputs = []
        for record in state.renders:
            suffix = "preview" if record.preview else "final"
            report = record.report
            assert report is not None, record
            assert report.frame_rate == "30/1"
            assert report.frames == round(report.duration_us * 30 / 1e6)
            assert (
                report.audio_offset_us == 0
                and abs(report.audio_duration_us - report.duration_us) <= 34_000
            )
            assert report.clipped_samples == 0
            if not record.preview:
                assert report.resolution == plan.brief.format.resolution
            file = self.output / f"{label}-{suffix}.mp4"
            shutil.copyfile(director.output(self.store, record), file)
            for point in report.frames_available:
                frame = director.frame(
                    self.store, project, saved.id, record, point.index
                )
                shutil.copyfile(
                    frame, self.output / f"{label}-{suffix}-{point.index}.jpg"
                )
            outputs.append(report.model_dump(mode="json"))
        revision = self.store.project_snapshot(project)
        cues = resolve_text(revision.project.timeline)
        self.data[label] = {
            "project_id": str(project),
            "session_id": str(saved.id),
            "reports": outputs,
            "timeline_revision": revision.revision,
            "captions": len(cues),
            "caption_boundaries_us": [cues[0].start_us, cues[-1].end_us]
            if cues
            else [],
            "measurements": self.metrics,
            "validation": validation.model_dump(mode="json"),
        }
        self.report.write_text(json.dumps(self.data, indent=2) + "\n")
        return state

    def landscape(self, earth, birds, narration):
        landscape = {"aspect": "16:9", "resolution": {"width": 1920, "height": 1080}}
        clips = []
        for i, start in enumerate((33, 82)):
            clip = self.output / f"licensed-source-{i}.mp4"
            if not clip.exists():
                ffmpeg(
                    "-ss",
                    start,
                    "-i",
                    earth,
                    "-ss",
                    7 + i * 33,
                    "-i",
                    narration,
                    "-t",
                    33,
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-vf",
                    "fps=30",
                    "-c:v",
                    "libx264",
                    "-threads",
                    1,
                    "-preset",
                    "ultrafast",
                    "-c:a",
                    "aac",
                    clip,
                )
            clips.append(clip)
        source = self.store.create("A story told above Earth", ProjectSettings())
        a, b, ref = self.store.import_generated(
            source.id, (*clips, birds), lambda: None
        )
        hashes = {
            item.id: sha(self.store.media_path(source.id, item.id))
            for item in (a, b, ref)
        }
        reference = director.analyze(
            self.store,
            source.id,
            ReferenceRequest(asset_id=ref.id, sample_us=18_000_000),
        )
        reference = self.stats(
            "landscape_reference",
            lambda: wait(
                lambda: director.reference(self.store, source.id, reference.id)
            ),
        )
        profile = director.save_profile(
            self.store, source=(source.id, reference.id), name="Natural footage timing"
        )
        transcript_ids = {}
        for asset in (a, b):
            job = transcriptions.start(
                self.store, source.id, asset.id, TranscriptionOptions(language="en")
            )
            result = self.stats(
                f"landscape_transcript_{len(transcript_ids) + 1}",
                lambda job_id=job.id: wait(
                    lambda: transcriptions.get(source.id, job_id)
                ),
            )
            transcript_ids[asset.id] = result.transcript_id
        brief = CreativeBrief.model_validate(
            {
                "objective": "A story told above Earth",
                "content": "education",
                "audience": "Documentary viewers",
                "duration_us": 66_000_000,
                "sources": [a.id, b.id],
                "references": [ref.id],
                "format": landscape,
                "camera": "fit",
                "visuals": "natural",
                "motion": 0.2,
                "audio": {"normalize": True, "compress": True},
            }
        )
        operations = [
            {
                "kind": "cut",
                "edit": {
                    "operation": "add",
                    "asset_id": item.id,
                    "clip_id": item.id,
                    "source_end_us": 33_000_000,
                },
            }
            for item in (a, b)
        ]
        operations.extend(
            [
                {"kind": "brief-treatment"},
                {
                    "kind": "camera",
                    "edit": {
                        "operation": "movement",
                        "clip_id": a.id,
                        "primitive": "slow-zoom",
                        "intensity": 0.1,
                        "start_us": 0,
                        "duration_us": 4_000_000,
                    },
                },
                {
                    "kind": "visual",
                    "edit": {
                        "operation": "grade",
                        "clip_id": b.id,
                        "controls": {"contrast": 0.08},
                    },
                },
                {"kind": "style", "profile": profile},
                {
                    "kind": "scene",
                    "edit": {
                        "operation": "template",
                        "template": "hero-introduction",
                        "start_us": 0,
                        "options": {
                            "title": "Earth from orbit",
                            "subtitle": "NASA views and LibriVox narration",
                            "duration_us": 1_200_000,
                            "intensity": 0.08,
                        },
                    },
                },
            ]
        )
        operations.extend(
            {
                "kind": "captions",
                "asset_id": item.id,
                "transcript_id": transcript_ids[item.id],
                "style": {"font_size": 38, "y": 85},
            }
            for item in (a, b)
        )
        plan = Plan.model_validate(
            {
                "project_id": source.id,
                "target_revision": 0,
                "brief": brief,
                "workflow": "reference-guided",
                "profile_id": profile.id,
                "stages": [
                    {
                        "title": "Assemble the narrated reel",
                        "action": {"kind": "edit", "operations": operations},
                    },
                    {"title": "Export the full HD reel", "action": {"kind": "export"}},
                ],
            }
        )
        self.run("landscape", source.id, plan)
        final = self.store.load(source.id).timeline
        assert (
            len(final.tracks[0].clips) == 2
            and final.camera
            and final.visual
            and final.motion
            and final.audio
            and final.scenes
        )
        assert resolve_text(final) and all(
            sha(self.store.media_path(source.id, key)) == value
            for key, value in hashes.items()
        )
        # Metadata-only input for the optional authenticated agent workflow.
        self.data["agent_fixture"] = {
            "project_id": str(source.id),
            "assets": [str(a.id), str(b.id)],
            "reference": str(ref.id),
            "profile": str(profile.id),
            "transcript": str(transcript_ids[a.id]),
        }
        self.report.write_text(json.dumps(self.data, indent=2) + "\n")

    def product(self):
        project = self.store.create("Fieldnotes product walkthrough", ProjectSettings())
        with website() as url:

            def capture():
                request = CaptureRequest(
                    url=url,
                    viewport=Viewport(preset="custom", width=840, height=480),
                    steps=(Screenshot(operation="screenshot"),),
                )
                approval = captures.approve(self.store, project.id, request)
                job = captures.start(self.store, project.id, approval, "screenshot")
                return wait(lambda: captures.get(project.id, job.id))

            captured = self.stats("product_capture", capture)
        (asset,) = captured.assets
        bed = self.output / "original-bed.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=f=180:d=7.2", "-af", "volume=0.22", bed)
        (music,) = self.store.import_generated(project.id, (bed,), lambda: None)
        brief = CreativeBrief.model_validate(
            {
                "objective": "Introduce Fieldnotes and show its planning workflow",
                "content": "product",
                "sources": [asset, music.id],
                "duration_us": 7_200_000,
                "format": {
                    "aspect": "16:9",
                    "resolution": {"width": 960, "height": 540},
                },
                "brand": {
                    "primary": "#245D57",
                    "accent": "#91DBB0",
                    "background": "#101B28",
                },
            }
        )
        recipe = Recipe.model_validate(
            {
                "workflow": "website-product-launch",
                "music_id": music.id,
                "sound_effects": True,
                "preview": False,
                "export": True,
                "approvals": False,
                "storyboard": {
                    "objective": brief.objective,
                    "target_duration_us": 7_200_000,
                    "scenes": [
                        {
                            "template": "hero-introduction",
                            "options": {
                                "title": "Fieldnotes",
                                "subtitle": "A workspace for your next plan",
                                "duration_us": 2_400_000,
                            },
                        },
                        {
                            "template": "browser-walkthrough",
                            "options": {
                                "title": "Open your workspace",
                                "assets": [asset],
                                "duration_us": 2_400_000,
                            },
                        },
                        {
                            "template": "feature-highlight",
                            "options": {
                                "title": "Capture the next decision",
                                "detail": "Review your plan in one place",
                                "duration_us": 2_400_000,
                            },
                        },
                    ],
                },
            }
        )
        original = sha(self.store.media_path(project.id, asset))
        self.run(
            "website",
            project.id,
            recipe_plan(self.store.load(project.id), 0, brief, recipe),
        )
        assert len(self.store.load(project.id).timeline.scenes) == 3
        assert original == sha(self.store.media_path(project.id, asset))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("workflow", choices=("landscape", "website"))
    parser.add_argument("--earth", type=Path)
    parser.add_argument("--birds", type=Path)
    parser.add_argument("--speech", type=Path)
    args = parser.parse_args()
    demo = Production(args.output.resolve())
    if args.workflow == "landscape":
        demo.landscape(args.earth, args.birds, args.speech)
    else:
        demo.product()


if __name__ == "__main__":
    main()
