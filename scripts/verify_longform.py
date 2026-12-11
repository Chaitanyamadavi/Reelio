"""Measure the production clipping pipeline against a caller-provided speech recording."""

import argparse
import json
import shutil
from hashlib import sha256
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from reelio_clipping.candidates import generate_candidates, page_candidates
from reelio_clipping.demo import Demo, probe, sha
from reelio_clipping.models import (
    AnalysisRequest,
    BatchRequest,
    CandidateRequest,
    ExportItem,
    Output,
    Produce,
    Style,
)
from reelio_clipping.production import produce
from reelio_clipping.repository import Repository
from reelio_core.typography import resolve_text
from reelio_render.scene_demo import timed


def wait(read, *, until=None):
    from time import sleep

    while True:
        result = read()
        if result.status not in {"running", "queued"} or (until and until(result)):
            return result
        sleep(0.2)


def verify(source, output, label, interrupt, width, shorts, batch_id=None):
    output.mkdir(parents=True, exist_ok=True)
    demo = Demo(output)
    records = demo.data
    metrics = records["benchmarks"]
    before = sha(source)
    index = records["sources"]
    if label in index:
        project, asset = demo.load(label)
        assert index[label]["sha256"] == before
    else:
        project, asset = timed(
            f"{label}_import", lambda: demo.create(label, source), metrics
        )
    repo = Repository(demo.store, project)
    request_id = UUID(index[label].setdefault("analysis_id", str(uuid4())))
    demo.save()
    request = AnalysisRequest(
        asset_ids=(asset.id,),
        speech="local",
        content="interview",
        request_id=request_id,
        transcription={"model": "tiny", "language": "en"},
    )
    started = monotonic()
    paused_data = records["analysis"].get(label, {}).get("recovery", {})

    def analyze():
        status = demo.jobs.start(demo.store, project, request, resume=request_id)
        if (
            interrupt
            and status.status in {"queued", "running"}
            and not index[label].get("already_interrupted")
        ):
            running = wait(
                lambda: demo.jobs.status(repo, status.id),
                until=lambda item: item.completed_chunks >= 1,
            )
            if running.status in {"running", "queued"}:
                demo.jobs.cancel(repo, status.id)
                cancelled = wait(lambda: demo.jobs.status(repo, status.id))
                assert (
                    cancelled.status == "cancelled" and cancelled.completed_chunks >= 1
                )
                paused_data.update(
                    completed_chunks=cancelled.completed_chunks,
                    time_to_cancel_s=monotonic() - started,
                )
                index[label]["already_interrupted"] = True
                demo.save()
                tick = monotonic()
                status = demo.jobs.start(
                    demo.store, project, request, resume=request_id
                )
                paused_data.update(
                    reused_chunks=status.reused_chunks,
                    restart_queue_s=monotonic() - tick,
                )
        complete = wait(lambda: demo.jobs.status(repo, status.id))
        if complete.status != "succeeded":
            raise RuntimeError(complete.error or complete.status)
        return complete

    had_analysis = f"{label}_analysis" in metrics and label in records["analysis"]
    status = timed(
        f"{label}_resume_run" if had_analysis else f"{label}_analysis", analyze, metrics
    )
    cache = timed(
        f"{label}_cache", lambda: demo.jobs.start(demo.store, project, request), metrics
    )
    assert cache.id == status.id and cache.status == "succeeded"
    result = records["analysis"][label] = {
        "job": str(status.id),
        "duration_us": status.duration_us,
        "transcription_s": status.transcription_s,
        "completed_chunks": status.completed_chunks,
        "elapsed_s": status.elapsed_s,
        "recovery": paused_data,
        "db_bytes": repo.path.stat().st_size,
        "relative_speed": round(
            status.duration_us / max(1_000_000, status.transcription_s * 1e6), 3
        ),
    }
    demo.save()
    candidate_request = CandidateRequest(
        revision=status.candidate_revision, duration_us=35_000_000, limit=20
    )
    existing = page_candidates(repo, status.id, 0, 20, False)
    if not existing.items:
        timed(
            f"{label}_rank",
            lambda: generate_candidates(repo, status.id, (asset,), candidate_request),
            metrics,
        )
    candidates = page_candidates(repo, status.id, 0, 20, False)
    selected = [
        candidate
        for candidate in candidates.items
        if 30_000_000 <= candidate.end_us - candidate.start_us <= 60_000_000
    ][:shorts]
    assert len(selected) == shorts
    produced = timed(
        f"{label}_produce",
        lambda: produce(
            demo.store,
            repo,
            status.id,
            Produce(
                revision=candidates.revision,
                candidate_ids=tuple(item.id for item in selected),
                style=Style(
                    name="Spoken excerpt",
                    captions="minimal",
                    camera="fit",
                    camera_intensity=0,
                    cut="off",
                    motion_intensity=0,
                ),
                output=Output(width=width, fps=30),
            ),
        ),
        metrics,
    )
    if any(item.error for item in produced.items):
        raise RuntimeError(produced)
    children = [item.short for item in produced.items]
    first = children[0]

    def preview():
        queued = demo.exports.start(
            demo.store, first.project_id, first.revision, preview=True
        )
        rendered = wait(lambda: demo.exports.get(first.project_id, queued.id))
        if rendered.status != "succeeded":
            raise RuntimeError(rendered.error)
        shutil.copyfile(
            demo.exports.output(demo.store, first.project_id, queued.id),
            output / f"{label}-preview.mp4",
        )

    if batch_id is None or not (output / f"{label}-preview.mp4").is_file():
        timed(f"{label}_preview", preview, metrics)
    items = tuple(
        ExportItem(project_id=short.project_id, revision=short.revision)
        for short in children
    )
    if batch_id is None:
        started_batch = demo.batches.start(
            demo.store, repo, demo.exports, BatchRequest(items=items)
        )
    else:
        existing = demo.batches.get(demo.store, repo, batch_id)
        if [(item.project_id, item.revision) for item in existing.items] != [
            (item.project_id, item.revision) for item in items
        ]:
            raise ValueError("The saved batch does not match the selected shorts.")
        started_batch = demo.batches.retry(
            demo.store, repo, demo.exports, batch_id, None
        )

    def complete_batch():
        from time import sleep

        while True:
            current = demo.batches.get(demo.store, repo, started_batch.id)
            if not any(item.status in {"queued", "running"} for item in current.items):
                if any(item.status != "succeeded" for item in current.items):
                    raise RuntimeError(current)
                return current
            sleep(0.2)

    batch = timed(f"{label}_batch", complete_batch, metrics)
    result["exports"] = []
    for i, child in enumerate(children, 1):
        file, _ = demo.batches.video(demo.store, repo, batch.id, child.project_id)
        target = output / f"{label}-{i}.mp4"
        shutil.copyfile(file, target)
        video, audio = probe(target)["streams"]
        captions = resolve_text(demo.store.load(child.project_id).timeline)
        assert (video["width"], video["height"], video["avg_frame_rate"]) == (
            width,
            width * 16 // 9,
            "30/1",
        )
        assert int(video["nb_frames"]) == round(float(video["duration"]) * 30)
        assert abs(float(video["duration"]) - float(audio["duration"])) <= 0.04
        assert (
            captions
            and max(caption.end_us for caption in captions)
            <= float(video["duration"]) * 1e6 + 33_334
        )
        assert sha(demo.store.media_path(child.project_id, asset.id)) == before
        result["exports"].append(
            {
                "file": target.name,
                "duration_s": float(video["duration"]),
                "frames": int(video["nb_frames"]),
                "width": width,
                "height": width * 16 // 9,
                "audio_start_s": float(audio["start_time"]),
                "video_start_s": float(video["start_time"]),
                "captions": len(captions),
                "first_caption_us": captions[0].start_us,
                "last_caption_us": captions[-1].end_us,
            }
        )
    assert sha(demo.store.media_path(project, asset.id)) == sha(source) == before
    result["source_sha256"] = before
    result["sha256_of_export_list"] = sha256(
        json.dumps(result["exports"], sort_keys=True).encode()
    ).hexdigest()
    demo.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("label")
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--width", type=int, default=360)
    parser.add_argument("--shorts", type=int, default=1)
    parser.add_argument(
        "--batch-id", type=UUID, help="Retry a previously recorded export batch."
    )
    args = parser.parse_args()
    verify(
        args.recording.resolve(),
        args.output.resolve(),
        args.label,
        args.interrupt,
        args.width,
        args.shorts,
        args.batch_id,
    )


if __name__ == "__main__":
    main()
