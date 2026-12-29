"""Battle Studio uses Reelio jobs for generation and revision-checked edits for assembly."""

import hashlib
import subprocess
from uuid import UUID, uuid5

import numpy as np
from fastapi import APIRouter, Request
from pydantic import ValidationError

from reelio_clipping.advanced import beat_grid
from reelio_clipping.templates import registered
from reelio_core.audio_models import AudioClip, AudioMix, AudioTrack
from reelio_core.battle import (
    CONTACT,
    Board,
    Direction,
    Evaluation,
    ProduceBattle,
    SaveBoard,
    Take,
    direct,
)
from reelio_core.camera import movement
from reelio_core.camera_models import Canvas
from reelio_core.cut import AddClip, TimelineState, apply_cut_batch
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import Project, Timeline
from reelio_core.recipe import EditRecipe
from reelio_core.visual import color_preset
from reelio_core.visual_models import Grade, VisualSettings
from reelio_gateway.generation_models import (
    Continuity,
    Generate,
    GenerationRequest,
    Shot,
)
from reelio_gateway.service import digest
from reelio_render.battle import Stage, ink, jpeg
from reelio_render.ffmpeg import build_plan
from reelio_render.generation import visual_input
from reelio_workflow.models import Run

from .generation import Assembly, generate, results
from .workflows import Jobs

router = APIRouter(prefix="/api/projects/{project_id}/battle", tags=["Battle Studio"])


@router.post("/plan")
def plan(project_id: UUID, body: Direction, jobs: Jobs) -> Board:
    jobs.store.load(project_id)
    return direct(body)


@router.post("/frames")
def frames(project_id: UUID, body: Board, jobs: Jobs):
    jobs.store.load(project_id)
    d = body.direction
    size = {"16:9": (480, 270), "9:16": (270, 480), "21:9": (560, 240)}[d.aspect]
    stage = Stage(d, size)
    return {
        "sheets": [jpeg(stage.sheet(f)) for f in (d.left, d.right)],
        "frames": [
            jpeg(stage.frame(b, 0.34 if b.action == "vault" else 0.61))
            for b in body.scenes
        ],
    }


@router.post("/save")
def save(project_id: UUID, body: SaveBoard, jobs: Jobs) -> TimelineState:
    def update(project):
        timeline = project.timeline.model_copy(update={"battle": body.board})
        try:
            Project.model_validate({**dict(project), "timeline": timeline})
        except ValidationError as exc:
            raise InvalidEdit(
                "Choose compatible costume, model and audio assets from this project."
            ) from exc
        return timeline

    return jobs.store.edit_timeline(project_id, body.revision, update)


def compile_board(project):
    board = project.timeline.battle
    if not board:
        raise InvalidEdit("Save a battle storyboard first.")
    d = board.direction
    media = {a.id: a for a in project.assets}
    shots = []
    for beat in board.scenes:
        take = Take(direction=d, beat=beat)
        source = media.get(beat.source_id)
        shots.append(
            Shot(
                battle=take,
                workflow=("stylize" if source.kind == "video" else "image")
                if source
                else "text",
                prompt=take.prompt(),
                seconds=beat.seconds,
                engine=beat.engine,
                profile=beat.profile,
                source_id=beat.source_id,
                movement=beat.camera,
                style="ink" if d.style == "anime" else "cinema",
                variant=beat.variant,
            )
        )
    return tuple(shots), Continuity(
        direction=d.direction(),
        reference_id=d.reference_id,
        accent=d.left.color,
        seed=d.seed,
    )


@router.post("/generate", status_code=202)
def produce(project_id: UUID, body: ProduceBattle, jobs: Jobs, request: Request) -> Run:
    try:
        shots, continuity = compile_board(
            jobs.store.export_snapshot(project_id, body.revision)
        )
        production = GenerationRequest(
            **body.model_dump(exclude={"schema_version"}),
            name="Battle Studio",
            scenes=shots,
            continuity=continuity,
        )
    except ValidationError as exc:
        raise InvalidEdit("Check scene selection, profile and prompt length.") from exc
    return generate(project_id, production, jobs, request)


def verified(project, run, store):
    items = results(run)
    shots, continuity = compile_board(project)
    if len(items) != len(shots) or any(
        not isinstance(t.action, Generate)
        or t.action.shot != shot
        or t.action.continuity != continuity
        for t, shot in zip(run.workflow.tasks, shots, strict=True)
    ):
        raise EditConflict(
            "Regenerate changed scenes before reviewing or assembling this board."
        )
    for item in items:
        if digest(store.media_path(project.id, item.asset_id)) != item.sha256:
            raise EditConflict("A generated scene changed.")
    return items


def inspect_frames(ffmpeg, path, beat, d):
    try:
        raw = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-filter_threads",
                "1",
                *visual_input(path),
                "-an",
                "-vf",
                f"fps=6/{beat.seconds},scale=128:96",
                "-frames:v",
                "6",
                "-threads",
                "1",
                "-pix_fmt",
                "bgr24",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=20,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        raw = b""
    if len(raw) != 6 * 96 * 128 * 3:
        return ["Incomplete decode"], 0
    pixels = (
        np.frombuffer(raw, dtype=np.uint8).reshape(6, 96, 128, 3).astype(np.float32)
    )
    movement = float(np.abs(np.diff(pixels, axis=0)).mean())
    issues = []
    if pixels.std(axis=(1, 2)).mean() < 7:
        issues.append("Low contrast or blank frames")
    if movement < 0.3:
        issues.append("Little or no motion")
    for f, side in zip((d.left, d.right), np.split(pixels, 2, axis=2), strict=True):
        matches = np.max(np.abs(side - ink(f.color)), axis=3) < 65
        if (matches.sum(axis=(1, 2)) >= 2).sum() < 2:
            issues.append(f"Check {f.name} costume color and screen side")
    return issues, round(movement, 2)


@router.get("/{run_id}/review")
def review(
    project_id: UUID, run_id: UUID, jobs: Jobs, request: Request
) -> list[Evaluation]:
    project = jobs.store.load(project_id)
    items = verified(project, jobs.journal.get(project_id, run_id), jobs.store)
    board = project.timeline.battle
    report = []
    for i, (item, beat) in enumerate(zip(items, board.scenes, strict=True)):
        issues, motion = inspect_frames(
            request.app.state.gateway.ffmpeg,
            jobs.store.media_path(project_id, item.asset_id),
            beat,
            board.direction,
        )
        if abs(item.duration_us - beat.seconds * 1000000) > 50000:
            issues.append("Duration mismatch")
        asset = next(a for a in project.assets if a.id == item.asset_id)
        w, h = map(int, board.direction.aspect.split(":"))
        if (
            not asset.resolution
            or abs(asset.resolution.width / asset.resolution.height - w / h) > 0.01
        ):
            issues.append("Framing mismatch")
        report.append(
            Evaluation(
                index=i,
                origin="procedural" if item.provider == "motion" else "model",
                issues=tuple(issues),
                motion=motion,
                reused=item.reused,
            )
        )
    return report


def fingerprint(timeline):
    return hashlib.sha256(
        timeline.model_dump_json(exclude={"battle", "battle_cut"}).encode()
    ).hexdigest()


def snap_end(end, beats, period):
    # The score loops. Never extend a take or trim through contact.
    cycle, offset = divmod(end, period)
    for beat in reversed(beats):
        if beat <= offset:
            target = cycle * period + beat
            break
    else:
        target = (cycle - 1) * period + beats[-1]
    return target if end - 180_000 <= target <= end else end


def contact_start(start, end):
    return start + round((end - start) * CONTACT)


def cut(project, run, items, store):
    board = project.timeline.battle
    key = fingerprint(project.timeline)
    if key not in (fingerprint(Timeline()), project.timeline.battle_cut):
        raise EditConflict(
            "This timeline contains other edits. Use a fresh project or undo manual changes before rebuilding."
        )
    assets = {a.id: a for a in project.assets}
    music = assets.get(board.music_id)
    impact = assets.get(board.impact_id)
    beats = (
        beat_grid(
            store,
            project.id,
            music,
            EditRecipe(beat_sync=True, music_id=music.id),
            project.assets,
            fallback_transients=True,
        )
        if music
        else ()
    )
    cursor = 0
    cuts = []
    effects = []
    for i, (item, b) in enumerate(zip(items, board.scenes, strict=True)):
        end = cursor + item.duration_us
        if beats and i < len(items) - 1:
            end = snap_end(end, beats, music.duration_us)
        cuts.append(
            AddClip(
                asset_id=item.asset_id,
                clip_id=uuid5(run.id, f"battle/{i}"),
                source_end_us=end - cursor,
            )
        )
        if impact and b.effect != "none":
            # Beat snapping may shorten this take. Place its contact cue against
            # the duration that actually made it into the cut.
            start = contact_start(cursor, end)
            length = min(impact.duration_us, end - start)
            effects.append(
                AudioClip(
                    asset_id=impact.id,
                    timeline_start_us=start,
                    source_end_us=length,
                    fade_out_us=min(length, 75000),
                )
            )
        cursor = end
    tracks = []
    if music:
        tracks.append(
            AudioTrack(
                name="Score",
                role="music",
                gain_db=-8,
                clips=(
                    AudioClip(
                        asset_id=music.id,
                        source_end_us=min(cursor, music.duration_us),
                        duration_us=cursor,
                        fade_out_us=250000,
                    ),
                ),
            )
        )
    if effects:
        tracks.append(AudioTrack(name="Contact", role="effects", clips=tuple(effects)))
    base = Timeline(
        battle=board, canvas=Canvas(aspect=board.direction.aspect, edge=720)
    )
    timeline = apply_cut_batch(
        project.model_copy(update={"timeline": base}), tuple(cuts)
    )
    style = registered(board.template).style
    cameras = []
    for clip, b in zip(timeline.tracks[0].clips, board.scenes, strict=True):
        if b.effect != "none":
            cameras.append(
                movement(
                    clip,
                    "impact-shake",
                    intensity=0.28 if board.direction.style == "cinematic" else 0.48,
                    start_us=int(b.seconds * 1000000 * CONTACT),
                    duration_us=240000,
                )
            )
        elif b.engine != "motion" and b.camera != "still":
            cameras.append(
                movement(
                    clip,
                    {"pan": "horizontal-pan", "push": "slow-zoom", "pull": "punch-out"}[
                        b.camera
                    ],
                    intensity=0.14,
                )
            )
    timeline = timeline.model_copy(
        update={
            "camera": tuple(cameras),
            "audio": AudioMix(tracks=tuple(tracks)) if tracks else None,
            "visual": VisualSettings(
                grades=(Grade(controls=color_preset(style.grade, 0.64)),)
            ),
        }
    )
    return timeline.model_copy(update={"battle_cut": fingerprint(timeline)})


@router.post("/{run_id}/assemble")
def assemble(
    project_id: UUID, run_id: UUID, body: Assembly, jobs: Jobs
) -> TimelineState:
    store = jobs.store
    token = uuid5(run_id, f"battle/{body.revision}")
    if store.planned_edit_revision(project_id, token) is not None:
        return store.timeline_state(project_id)
    project = store.export_snapshot(project_id, body.revision)
    run = jobs.journal.get(project_id, run_id)
    items = verified(project, run, store)
    try:
        timeline = cut(project, run, items, store)
        build_plan(Project.model_validate({**dict(project), "timeline": timeline}))
    except ValidationError as exc:
        raise InvalidEdit(
            "Check shot lengths, audio and framing before assembly."
        ) from exc
    store.apply_planned_edit(project_id, body.revision, token, lambda _: timeline)
    return store.timeline_state(project_id)
