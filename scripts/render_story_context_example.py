"""Render a ranked question-and-answer short from generated source footage."""

import argparse
import json
import shutil
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from reelio_clipping.analysis import AnalysisJobs, store_input
from reelio_clipping.candidates import generate_candidates
from reelio_clipping.models import (
    AnalysisRequest,
    CandidateRequest,
    Output,
    Produce,
    TranscriptInput,
)
from reelio_clipping.production import produce
from reelio_clipping.repository import Repository
from reelio_core.models import ProjectSettings, TimedText
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs
from render_short_form_examples import ffmpeg, probe, wait


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="reelio-story-") as directory:
        work = Path(directory)
        lines = (
            ("Why does the fold matter?", 400_000),
            ("Because the fold redirects the light.", 2_700_000),
            ("The next lesson is about the stand.", 6_100_000),
        )
        cues = []
        voices = []
        for index, (text, start) in enumerate(lines):
            voice = work / f"speech-{index}.wav"
            ffmpeg("-f", "lavfi", "-i", f"flite=text={text}:voice=slt", voice)
            t = float(probe(voice, "format=duration")["format"]["duration"])
            cues.append(
                TimedText(
                    text=text, start_us=start, end_us=start + round(t * 1_000_000)
                )
            )
            voices += ["-i", voice]
        source = work / "Fold interview.mp4"
        graph = (
            ";".join(
                f"[{index + 1}:a]adelay={start // 1000}[line{index}]"
                for index, (_, start) in enumerate(lines)
            )
            + ";[line0][line1][line2]amix=inputs=3:normalize=0,apad[audio]"
        )
        artwork = (
            "drawgrid=w=24:h=24:t=1:c=white@0.15,"
            "drawbox=x=78:y=160:w=204:h=238:c=0xE9D3A3:t=fill,"
            "drawbox=x=175:y=160:w=7:h=238:c=0x614131:t=fill,"
            "drawtext=text=FOLD STUDY:x=(w-tw)/2:y=76:fontsize=25:fontcolor=white"
        )
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=0x2C3655:s=360x640:r=24:d=8.5",
            *voices,
            "-filter_complex",
            graph,
            "-map",
            "0:v",
            "-map",
            "[audio]",
            "-vf",
            artwork,
            "-t",
            "8.5",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            source,
        )
        store = ProjectStore(work / "projects")
        project = store.create("Fold story", ProjectSettings())
        (asset,) = store.import_generated(project.id, (source,), lambda: None)
        repo = Repository(store, project.id)
        store_input(repo, asset, TranscriptInput(asset_id=asset.id, cues=tuple(cues)))
        jobs, exports = AnalysisJobs("ffmpeg", work), ExportJobs()
        try:
            queued = jobs.start(
                store,
                project.id,
                AnalysisRequest(
                    asset_ids=(asset.id,), speech="provided", content="interview"
                ),
            )
            wait(partial(jobs.status, repo, queued.id))
            ranked = generate_candidates(
                repo,
                queued.id,
                (asset,),
                CandidateRequest(revision=0, duration_us=5_000_000),
            )
            chosen = ranked.items[0]
            assert any(
                "question-and-answer" in reason for reason in chosen.explanations
            ), chosen
            assert "next lesson" not in chosen.excerpt
            produced = produce(
                store,
                repo,
                queued.id,
                Produce(
                    revision=ranked.revision,
                    candidate_ids=(chosen.id,),
                    output=Output(width=288, fps=24),
                ),
            ).items[0]
            if produced.short is None:
                raise RuntimeError(produced.error)
            short = produced.short
            job = exports.start(store, short.project_id, short.revision)
            wait(partial(exports.get, short.project_id, job.id))
            target = destination / "fold-question-and-answer.mp4"
            shutil.copyfile(exports.output(store, short.project_id, job.id), target)
            print(
                json.dumps(
                    {
                        "candidate": chosen.model_dump(mode="json"),
                        "render": probe(
                            target,
                            "stream=codec_type,width,height,r_frame_rate,nb_frames:format=duration",
                        ),
                    },
                    indent=2,
                )
            )
        finally:
            exports.shutdown()
            jobs.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
