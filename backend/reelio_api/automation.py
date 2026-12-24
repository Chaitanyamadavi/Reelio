"""Editor-only coordination for local analysis, agent direction and Director plans."""

import importlib.util
import logging
from collections import OrderedDict
from threading import Event, Lock, Thread
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints

from reelio_core.audio import AddAudio
from reelio_core.audio_models import Enhancement
from reelio_core.cut import AddClip, DeleteClip
from reelio_core.errors import EditConflict, InvalidEdit, ProjectNotFound
from reelio_core.models import TextElement, TextStyle
from reelio_core.store import write_document
from reelio_director import agent
from reelio_director.models import CreativeBrief, Feedback, Format, ReferenceRequest
from reelio_director.plans import (
    Audio,
    BriefTreatment,
    Camera,
    Captions,
    Cut,
    EditAction,
    Plan,
    Refinement,
    RenderAction,
    Stage,
    Text,
)
from reelio_director.sessions import read_document
from reelio_transcribe.models import TranscriptionOptions

from .director import director
from .editing import Jobs
from .projects import Store
from .security import editor_request
from .typography import transcriptions

LOG = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["automation"])
STYLES = {
    "clean-cut": ("natural", "fit", 39, 82),
    "caption-studio": ("natural", "center", 58, 85),
    "podcast-polish": ("soft-portrait", "stable-push", 50, 77),
    "cinematic-intro": ("cinematic", "stable-push", 66, 66),
    "product-showcase": ("clean-product", "center", 48, 24),
    "custom": ("natural", "fit", 44, 79),
}


class Instruction(BaseModel):
    model_config = {"extra": "forbid"}
    provider: agent.Provider
    style: agent.Style = "custom"
    instruction: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=1400)
    ] = ""
    sources: Annotated[tuple[UUID, ...], Field(max_length=12)] = ()
    references: Annotated[tuple[UUID, ...], Field(max_length=2)] = ()
    session: UUID | None = None
    authorized: Literal[True]


class ProposedCut(BaseModel):
    asset_id: UUID
    source_start_us: int
    source_end_us: int


class EditReview(BaseModel):
    plan_id: UUID
    aspect: str
    title: str | None
    captions: bool
    cuts: Annotated[tuple[ProposedCut, ...], Field(max_length=12)]


class Job(BaseModel):
    id: UUID
    project: UUID
    session: UUID
    status: Literal["working", "ready", "cancelled", "failed"] = "working"
    stage: str = "Checking footage"
    style: agent.Style = "custom"
    summary: str = ""
    warning: str = ""
    review: EditReview | None = None


def _review(plan):
    operations = plan.stages[0].action.operations
    return EditReview(
        plan_id=plan.id,
        aspect=plan.brief.format.aspect,
        title=next(
            (
                op.element.text
                for op in operations
                if isinstance(op, Text) and op.element
            ),
            None,
        ),
        captions=any(isinstance(op, Captions) for op in operations),
        cuts=tuple(
            ProposedCut.model_validate(op.edit, from_attributes=True)
            for op in operations
            if isinstance(op, Cut) and isinstance(op.edit, AddClip)
        ),
    )


def _current_shots(project, saved, videos):
    """Only share cut timing that still matches an applied, session-owned edit."""
    timeline = project.timeline
    if timeline.scenes or any(track.clips for track in timeline.tracks[1:]):
        return None
    clips = (
        sorted(timeline.tracks[0].clips, key=lambda clip: clip.timeline_start_us)
        if timeline.tracks
        else []
    )
    if not clips:
        return []
    indices = {item.id: index for index, item in enumerate(videos, 1)}
    for version in reversed(saved.versions):
        if not version.receipts or version.receipts[0].status != "succeeded":
            continue
        action = version.plan.stages[0].action
        if not isinstance(action, EditAction):
            continue
        added = [
            op.edit
            for op in action.operations
            if isinstance(op, Cut) and isinstance(op.edit, AddClip)
        ]
        if not added:
            continue
        if len(added) != len(clips) or len(added) > 12:
            return None
        rows = []
        for i, (clip, edit) in enumerate(zip(clips, added, strict=True)):
            if (
                clip.id != uuid5(saved.id, f"shot-{i}")
                or clip.id != edit.clip_id
                or clip.asset_id not in indices
                or clip.asset_id != edit.asset_id
                or clip.source_start_us != edit.source_start_us
                or clip.source_end_us != edit.source_end_us
                or clip.timeline_start_us != edit.timeline_start_us
            ):
                return None
            rows.append(
                {
                    "source": indices[clip.asset_id],
                    "start": clip.source_start_us / 1e6,
                    "end": clip.source_end_us / 1e6,
                }
            )
        return rows
    return None


def _shots(direction, videos):
    result = []
    if direction.shots:
        for shot in direction.shots:
            if not 1 <= shot.source <= len(videos):
                raise InvalidEdit(
                    "The proposed cut referred to footage outside this edit."
                )
            asset = videos[shot.source - 1]
            start, end = round(shot.start * 1e6), round(shot.end * 1e6)
            if (
                not 0 <= start < end <= asset.duration_us + 20_000
                or min(end, asset.duration_us) - start < 100_000
            ):
                raise InvalidEdit(
                    "The proposed cut was outside the source duration. Ask for a new edit."
                )
            result.append((asset, start, min(end, asset.duration_us)))
        if sum(end - start for _, start, end in result) > 900_000_000:
            raise InvalidEdit("The proposed edit exceeds fifteen minutes.")
        return result
    remaining = 30_000_000
    for asset in videos:
        end = min(asset.duration_us, remaining)
        if end >= 100_000:
            result.append((asset, 0, end))
            remaining -= end
    return result


def _plan(snapshot, saved, brief, direction, style, videos, transcript_ids):
    project = snapshot.project
    look, camera, font, position = STYLES[style]
    clips = [clip for track in project.timeline.tracks for clip in track.clips]
    has_manual = _current_shots(project, saved, videos) is None
    operations = []
    shot_ids = [c.id for c in sorted(clips, key=lambda c: c.timeline_start_us)]
    total = max(
        (
            clip.timeline_start_us + clip.source_end_us - clip.source_start_us
            for clip in clips
        ),
        default=0,
    )
    total = max(total, *(scene.end_us for scene in project.timeline.scenes), 0)
    if not has_manual and (not clips or direction.shots):
        new_shots = _shots(direction, videos)
        shot_ids = [uuid5(saved.id, f"shot-{i}") for i in range(len(new_shots))]
        operations.extend(Cut(edit=DeleteClip(clip_id=clip.id)) for clip in clips)
        total = 0
        for index, (asset, start, end) in enumerate(new_shots):
            operations.append(
                Cut(
                    edit=AddClip(
                        asset_id=asset.id,
                        clip_id=shot_ids[index],
                        timeline_start_us=total,
                        source_start_us=start,
                        source_end_us=end,
                    )
                )
            )
            total += end - start
    if total < 100_000:
        raise InvalidEdit("Add video footage before requesting an edit.")
    title_id = uuid5(saved.id, "opening-title")
    font_size = max(22, min(84, round(font * (0.83 + direction.intensity * 0.34))))
    title_style = TextStyle(
        font_weight="bold",
        font_size=font_size,
        y=position,
        colour=direction.accent if style == "cinematic-intro" else "#FFFFFF",
        background="#181424"
        if style in {"product-showcase", "podcast-polish"}
        else None,
        outline=3,
    )
    caption_style = TextStyle(
        font_size=font_size if style == "caption-studio" else 43,
        font_weight="bold",
        y=88,
        accent=direction.accent,
        effect="highlight" if style in {"caption-studio", "podcast-polish"} else "none",
    )
    output = brief.model_copy(
        update={
            "duration_us": min(900_000_000, max(500_000, total)),
            "format": Format(aspect=direction.aspect),
            "pace": direction.pace,
            "intensity": direction.intensity,
            "camera": camera,
            "audio": Enhancement(
                normalize=True, compress=style in {"podcast-polish", "caption-studio"}
            ),
            "visuals": look,
        }
    )
    if clips and not has_manual and project.timeline.camera and not direction.shots:
        operations.append(Refinement(zoom_intensity=direction.intensity))
    operations.append(BriefTreatment())
    if direction.canvas:
        from reelio_api.camera import SetCanvas
        from reelio_core.camera_models import Canvas, FramingOverride
        from reelio_core.canvas import CanvasChange
        from reelio_core.visual_models import VideoBackground

        spec = direction.canvas
        background = None
        if spec.background != "keep":
            background = VideoBackground(
                mode="solid" if spec.background == "black" else spec.background,
                color="#000000",
            )
        framing = FramingOverride(mode=spec.mode, scale=spec.scale, x=spec.x, y=spec.y)
        if spec.clip_number is None:
            canvas = Canvas(
                aspect=direction.aspect if spec.sizing == "preset" else spec.sizing,
                edge=spec.edge if spec.sizing == "preset" else None,
                width=spec.width,
                height=spec.height,
                framing=framing,
            )
            operations.append(
                Camera(
                    edit=SetCanvas(
                        change=CanvasChange(canvas=canvas, background=background)
                    )
                )
            )
        elif background:
            operations.append(
                Camera(edit=SetCanvas(change=CanvasChange(background=background)))
            )
        if spec.clip_number is not None:
            if spec.clip_number > len(shot_ids):
                raise InvalidEdit("Choose a shot in the proposed timeline.")
            reset = spec.mode == "inherit"
            operations.append(
                Camera(
                    edit=SetCanvas(
                        change=CanvasChange(
                            clip_id=shot_ids[spec.clip_number - 1],
                            reset=reset,
                            framing=None if reset else framing,
                        )
                    )
                )
            )
    if style != "clean-cut" or saved.versions:
        operations.append(
            Text(
                operation="edit"
                if any(item.id == title_id for item in project.timeline.text)
                else "add",
                element=TextElement(
                    id=title_id,
                    text=direction.title,
                    start_us=0,
                    end_us=min(
                        total, 1_500_000 if direction.pace == "quick" else 2_500_000
                    ),
                    style=title_style,
                ),
            )
        )
    for asset_id, transcript in transcript_ids:
        operations.append(
            Captions(
                transcript_id=transcript,
                asset_id=asset_id,
                replace=True,
                style=caption_style,
                density="dense" if direction.pace == "quick" else "balanced",
            )
        )
    if (
        not saved.versions
        and style in {"cinematic-intro", "product-showcase"}
        and total >= 350_000
    ):
        operations.append(
            Audio(
                edit=AddAudio(
                    operation="add_clip",
                    role="effects",
                    sound="whoosh",
                    source_end_us=350_000,
                    gain_db=-24,
                )
            )
        )
    edit = Stage(
        title="Apply the proposed edit",
        approval=True,
        action=EditAction(operations=tuple(operations)),
    )
    preview = Stage(
        title="Prepare your preview",
        depends_on=(edit.id,),
        action=RenderAction(kind="preview"),
    )
    export = Stage(
        title="Export the reviewed video",
        depends_on=(preview.id,),
        approval=True,
        action=RenderAction(kind="export"),
    )
    return Plan(
        project_id=project.id,
        target_revision=snapshot.revision,
        brief=output,
        stages=(edit, preview, export),
    )


def _sample_windows(duration_us):
    """Share eight seconds across separate intervals for longer recordings."""
    if not duration_us or duration_us < 16_000_000:
        return ((0, 8_000_000),)
    # The agent's shot schema limits source positions to one hour.
    end = min(duration_us, 3_600_000_000)
    return (
        (0, 4_000_000),
        (end // 2 - 1_000_000, 2_000_000),
        (end - 2_000_000, 2_000_000),
    )


def _sample_traits(start_us, metrics):
    return {
        "start_seconds": round(start_us / 1e6, 3),
        "sampled_seconds": round(metrics.sampled_us / 1e6, 3),
        "cut_times": [round(cut / 1e6, 3) for cut in metrics.cuts[:12]],
        "average_shot_seconds": round(metrics.average_shot_us / 1e6, 3),
        "movement": round(metrics.movement, 2),
        "silence_fraction": metrics.silence,
        "audio_activity": metrics.audio_activity,
        "beat_candidates": metrics.sampled_beat_candidates,
        "cuts_near_beats": metrics.beat_cut_matches,
        "colours": list(metrics.colours[:5]),
        "contrast": round(metrics.contrast, 3),
        "saturation": round(metrics.saturation, 3),
        "aspect": metrics.aspect,
    }


class Automation:
    def __init__(self):
        self.lock = Lock()
        self.jobs: OrderedDict[UUID, Job] = OrderedDict()
        self.worker = None

    def _update(self, key, **changes):
        with self.lock:
            self.jobs[key] = self.jobs[key].model_copy(update=changes)

    def status(self, project, key=None):
        with self.lock:
            item = (
                self.jobs.get(key)
                if key
                else next(
                    (
                        item
                        for item in reversed(self.jobs.values())
                        if item.project == project
                    ),
                    None,
                )
            )
            if item and item.project != project:
                return None
            return item

    @staticmethod
    def _pointer(projects, project):
        return projects.director_directory(project) / "latest-agent-edit.json"

    def latest(self, projects, project):
        current = self.status(project)
        if current:
            return current
        path = self._pointer(projects, project)
        if not path.exists() and not path.is_symlink():
            return None
        saved = read_document(Job, path, "The last agent edit could not be read.")
        if saved.project != project:
            raise InvalidEdit("Invalid saved agent edit.")
        if saved.status == "working":
            return saved.model_copy(
                update={
                    "status": "cancelled",
                    "stage": "Previous agent request interrupted.",
                }
            )
        return saved

    def start(self, projects, exports, project, body, gateway):
        snapshot = projects.project_snapshot(project)
        with self.lock:
            if self.worker:
                raise EditConflict("An agent edit is already in progress.")
            saved = (
                director.load(projects, project, body.session) if body.session else None
            )
            if saved and (
                saved.finalized or director.state(saved).status in {"running", "queued"}
            ):
                raise EditConflict("Finish the current edit before requesting another.")
            if body.style == "custom" and not body.instruction:
                raise InvalidEdit("Describe the edit you want.")
            if saved and (body.sources or body.references):
                raise InvalidEdit(
                    "Refinements use the footage already authorized for this session."
                )
            assets = {item.id: item for item in snapshot.project.assets}
            references = saved.brief.references if saved else body.references
            sources = saved.brief.sources if saved else body.sources
            if not sources:
                sources = tuple(
                    item.id
                    for item in assets.values()
                    if item.kind == "video" and item.id not in references
                )[:12]
            if len(set(sources) | set(references)) != len(sources) + len(references):
                raise InvalidEdit("Choose separate footage and reference videos.")
            if (
                any(
                    identifier not in assets or assets[identifier].kind != "video"
                    for identifier in (*sources, *references)
                )
                or not sources
            ):
                raise InvalidEdit(
                    "Choose at least one imported video and use videos as references."
                )
            videos = [
                assets[identifier]
                for identifier in sources
                if assets[identifier].duration_us
            ]
            if not videos:
                raise InvalidEdit("The footage needs a readable duration.")
            brief = CreativeBrief(
                objective=body.instruction
                or f"Make a finished {body.style.replace('-', ' ')} edit.",
                sources=sources,
                references=references,
            )
            saved = saved or director.create(projects, project, brief)
            job = Job(id=uuid4(), project=project, session=saved.id, style=body.style)
            cancelled = Event()
            worker = Thread(
                target=self._run,
                args=(
                    projects,
                    exports,
                    snapshot,
                    saved,
                    brief,
                    body,
                    videos,
                    job.id,
                    cancelled,
                    gateway,
                ),
                daemon=True,
            )
            write_document(job, self._pointer(projects, project))
            self.jobs[job.id] = job
            if len(self.jobs) > 64:
                self.jobs.popitem(last=False)
            self.worker = (job.id, cancelled, worker)
            try:
                worker.start()
            except RuntimeError:
                self.worker = None
                self.jobs.pop(job.id)
                raise
            return job

    def _measure(self, projects, project, asset, cancelled):
        deadline = monotonic() + 25
        samples = []
        for start_us, sample_us in _sample_windows(asset.duration_us):
            if cancelled.is_set():
                raise agent.AgentCancelled()
            request = ReferenceRequest(
                asset_id=asset.id, start_us=start_us, sample_us=sample_us
            )
            result = director.analyze(projects, project, request, cancelled=cancelled)
            while result.status in {"queued", "running"}:
                if cancelled.wait(0.15):
                    raise agent.AgentCancelled()
                if monotonic() > deadline:
                    cancelled.set()
                    raise agent.AgentError(
                        "Footage analysis took too long. Try a shorter source or reference."
                    )
                result = director.reference(projects, project, result.id)
            if cancelled.is_set():
                raise agent.AgentCancelled()
            if result.metrics:
                samples.append(_sample_traits(start_us, result.metrics))
        return samples

    def _captions(self, projects, project, sources, cancelled):
        if (
            not importlib.util.find_spec("faster_whisper")
            or not transcriptions.model_cache.is_dir()
        ):
            return (
                [],
                "Timed captions need the optional local speech model. Your video will still be edited.",
            )
        options = TranscriptionOptions()
        result = []
        for asset in sources[:3]:
            record = transcriptions.start(projects, project, asset.id, options)
            deadline = monotonic() + 240
            while record.status in {"queued", "running"}:
                if cancelled.wait(0.2) or monotonic() >= deadline:
                    transcriptions.cancel_job(project, record.id)
                    if cancelled.is_set():
                        raise agent.AgentCancelled()
                    return (
                        result,
                        "Captioning took too long; the edit uses the captions already available.",
                    )
                record = transcriptions.get(project, record.id)
            if record.transcript_id:
                transcript = transcriptions.load(
                    projects, project, record.transcript_id
                )
                if transcript.segments and all(
                    segment.words for segment in transcript.segments
                ):
                    result.append((asset.id, record.transcript_id))
        return result, "" if len(result) == len(
            sources
        ) else "Timed captions were unavailable for some footage."

    def _run(
        self,
        projects,
        exports,
        snapshot,
        saved,
        brief,
        body,
        videos,
        key,
        cancelled,
        gateway,
    ):
        project = snapshot.project.id
        try:
            context = {
                "instruction": brief.objective,
                "style": body.style,
                "sources": [
                    {
                        "number": i,
                        "duration": round(item.duration_us / 1e6, 3),
                        "audio": item.has_audio,
                    }
                    for i, item in enumerate(videos, 1)
                ],
                "reference_traits": [],
                "refining": bool(saved.versions),
                "current_shots": _current_shots(snapshot.project, saved, videos),
                "previous_direction": saved.brief.objective if saved.versions else None,
                "active_frame": saved.brief.format.aspect if saved.versions else None,
            }
            self._update(key, stage="Analyzing footage locally")
            for i, item in enumerate(videos[:3]):
                traits = self._measure(projects, project, item, cancelled)
                if traits:
                    context["sources"][i]["samples"] = traits
            assets = {item.id: item for item in snapshot.project.assets}
            for identifier in brief.references:
                traits = self._measure(projects, project, assets[identifier], cancelled)
                if traits:
                    context["reference_traits"].append({"samples": traits})
            self._update(key, stage="Your agent is planning the edit")
            direction = gateway.direct(
                body.provider,
                context,
                cancelled,
                agent.Direction,
                agent.proposal_instruction(),
            )
            style = direction.style if body.style == "custom" else body.style
            transcripts, warning = [], ""
            if style in {"caption-studio", "podcast-polish"}:
                self._update(key, stage="Preparing captions locally")
                transcripts, warning = self._captions(
                    projects,
                    project,
                    [item for item in videos if item.has_audio],
                    cancelled,
                )
            self._update(key, stage="Checking the proposed edit")
            plan = _plan(snapshot, saved, brief, direction, style, videos, transcripts)
            review = _review(plan)
            if direction.shots and not review.cuts:
                warning = " ".join(
                    filter(
                        None,
                        (
                            "Manual edits are present. Reelio will keep the current cuts and apply only the treatment.",
                            warning,
                        ),
                    )
                )
            feedback = Feedback(text=brief.objective) if saved.versions else None
            with self.lock:
                if cancelled.is_set():
                    raise agent.AgentCancelled()
                revision = director.install(
                    projects, project, saved.id, saved.revision, plan, feedback
                )
                director.start(
                    projects, project, saved.id, exports, revision.current.plan.id
                )
                self.jobs[key] = self.jobs[key].model_copy(
                    update={
                        "status": "ready",
                        "stage": "Ready for your approval",
                        "style": style,
                        "summary": direction.summary,
                        "review": review,
                        "warning": warning,
                    }
                )
        except agent.AgentCancelled:
            self._update(key, status="cancelled", stage="Edit cancelled")
        except (agent.AgentError, InvalidEdit, EditConflict) as error:
            self._update(key, status="failed", stage=str(error))
        except Exception:
            LOG.exception("Agent edit failed")
            self._update(
                key,
                status="failed",
                stage="Reelio could not prepare this edit. Try again.",
            )
        finally:
            with self.lock:
                try:
                    write_document(self.jobs[key], self._pointer(projects, project))
                except Exception:
                    LOG.exception("Could not save agent status")
                self.worker = None

    def cancel(self, project, key):
        with self.lock:
            item = self.jobs.get(key)
            if not item or item.project != project:
                raise ProjectNotFound("Agent request not found.")
            if self.worker and self.worker[0] == key and item.status == "working":
                self.worker[1].set()
            return item

    def shutdown(self):
        with self.lock:
            worker = self.worker
            if worker:
                worker[1].set()
        if worker:
            worker[2].join(timeout=10)


automation = Automation()


@router.get("/editor/agents")
def agents():
    return {"codex": agent.detect("codex"), "claude": agent.detect("claude")}


@router.post("/projects/{project}/automation", status_code=202)
def start(
    project: UUID, body: Instruction, request: Request, projects: Store, exports: Jobs
):
    if not editor_request(request):
        raise InvalidEdit("Authorize the agent from the editor.")
    return automation.start(projects, exports, project, body, request.app.state.gateway)


@router.get("/projects/{project}/automation")
def status(project: UUID, projects: Store):
    projects.load(project)
    return automation.latest(projects, project)


@router.post("/projects/{project}/automation/{job}/cancel")
def cancel(project: UUID, job: UUID, request: Request):
    if not editor_request(request):
        raise InvalidEdit("Cancel the edit from the editor.")
    return automation.cancel(project, job)
