"""Generate template previews locally using Reelio's production and FFmpeg paths.

PYTHONPATH=backend backend/.venv/bin/python scripts/render_template_examples.py
"""

import subprocess
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from reelio_clipping.analysis import store_input
from reelio_clipping.models import Output, Produce, TranscriptInput
from reelio_clipping.production import whole_video
from reelio_clipping.repository import Repository
from reelio_clipping.templates import REGISTRY, FullVideo
from reelio_core.models import ProjectSettings, Resolution
from reelio_core.store import ProjectStore
from reelio_render.ffmpeg import build_plan, render_mp4
from render_short_form_examples import fixture


def main():
    assets = Path(__file__).resolve().parents[1] / "frontend/src/assets"
    destination = assets / "templates"
    destination.mkdir(exist_ok=True)
    with TemporaryDirectory() as folder:
        work = Path(folder)
        video, _, _, cues = fixture(work, False)
        clip = work / "sample.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", video, "-t", "5", "-threads", "2", clip],
            check=True,
        )
        store = ProjectStore(work / "projects")
        parent = store.create("Fold Lamp", ProjectSettings())
        source, face = store.import_generated(
            parent.id, [clip, assets / "clean-cut-before.mp4"], lambda: None
        )
        repo = Repository(store, parent.id)
        store_input(
            repo,
            source,
            TranscriptInput(
                asset_id=source.id,
                cues=tuple(c for c in cues if c.end_us <= source.duration_us),
            ),
        )
        for key, item in REGISTRY.items():
            if (assets / f"{key}.mp4").exists() or (
                assets / "backgrounds" / f"{key}.mp4"
            ).exists():
                continue
            print(key, flush=True)
            plan = Produce(
                template_id=key,
                revision=0,
                output=Output(width=720),
                facecam_id=face.id if item.composition == "facecam" else None,
            )
            short = (
                whole_video(store, repo, FullVideo(asset_id=source.id, plan=plan))
                .items[0]
                .short
            )
            project = store.load(short.project_id)
            rendered = work / (key + ".mp4")
            render_mp4(
                build_plan(project, resolution=Resolution(width=252, height=448)),
                partial(store.media_path, project.id),
                rendered,
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    rendered,
                    "-an",
                    "-c:v",
                    "copy",
                    "-movflags",
                    "+faststart",
                    destination / rendered.name,
                ],
                check=True,
            )


if __name__ == "__main__":
    main()
