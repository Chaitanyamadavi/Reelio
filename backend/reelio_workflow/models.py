from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from reelio_core.camera_models import Canvas
from reelio_core.errors import InvalidEdit
from reelio_core.models import Name
from reelio_core.schema import Duration, SchemaV1, Timestamp
from reelio_director.plans import EditAction
from reelio_gateway.generation_models import Generate, SceneResult
from reelio_gateway.models import MEDIA, Completion, Inference
from reelio_intelligence.models import ClipSpeech, Dialogue, Indexed, IndexMedia
from reelio_render.control import Mode

from .production import Delegate, Production, Receipt, production_tasks

TaskId = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,47}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ImportVideo(SchemaV1):
    kind: Literal["import"] = "import"
    asset_id: UUID | None = None
    upload_id: UUID | None = None

    @model_validator(mode="after")
    def source(self):
        if (self.asset_id is None) == (self.upload_id is None):
            raise ValueError("Supply one existing asset or a staged upload.")
        return self


class Analyze(SchemaV1):
    kind: Literal["analyze"] = "analyze"


class Select(SchemaV1):
    kind: Literal["select"] = "select"
    duration_us: Duration
    start_us: Timestamp | None = None


class Edit(SchemaV1):
    kind: Literal["edit"] = "edit"
    treatment: EditAction | None = None


class Render(SchemaV1):
    canvas: Canvas | None = Field(default=None, exclude_if=lambda v: v is None)
    kind: Literal["render"] = "render"
    mode: Mode = "eco"


class Export(SchemaV1):
    canvas: Canvas | None = Field(default=None, exclude_if=lambda v: v is None)
    kind: Literal["export"] = "export"
    mode: Mode = "eco"


Action = Annotated[
    ImportVideo
    | Analyze
    | Select
    | Edit
    | Render
    | Export
    | Inference
    | Generate
    | Delegate
    | IndexMedia
    | ClipSpeech,
    Field(discriminator="kind"),
]


class Resources(SchemaV1):
    cpu: int = Field(default=1, ge=1, le=1024)
    ram_mib: int = Field(default=32, ge=1, le=1048576)
    gpu_mib: int = Field(default=0, ge=0, le=1048576)


class RetryPolicy(SchemaV1):
    max_attempts: int = Field(default=2, ge=1, le=8)
    backoff_s: float = Field(default=1, ge=0, le=300)


class Task(SchemaV1):
    id: TaskId
    action: Action
    needs: tuple[TaskId, ...] = Field(default=(), max_length=32)
    approval: bool = False
    resources: Resources = Resources()
    retry: RetryPolicy = RetryPolicy()
    timeout_s: float = Field(default=1500, gt=0, le=86400)

    @property
    def gated(self):
        return (
            self.approval
            or (isinstance(self.action, Generate) and self.action.remote)
            or self.action.kind in ("edit", "export", "model", "clip_speech")
            or (self.action.kind == "media_index" and self.action.deep)
        )


def _stable_ids(value, namespace, path):
    """Give omitted Director element IDs the same value on submission replay."""
    if isinstance(value, BaseModel):
        updates = {}
        for name, field in type(value).model_fields.items():
            item = getattr(value, name)
            nested = f"{path}/{name}"
            if field.default_factory is uuid4 and name not in value.model_fields_set:
                updates[name] = uuid5(namespace, nested)
            elif isinstance(item, (BaseModel, tuple)):
                updates[name] = _stable_ids(item, namespace, nested)
        return value.model_copy(update=updates)
    if isinstance(value, tuple):
        return tuple(
            _stable_ids(v, namespace, f"{path}/{i}") for i, v in enumerate(value)
        )
    return value


class Workflow(SchemaV1):
    name: Name
    request_id: UUID
    revision: Timestamp
    tasks: tuple[Task, ...] = Field(min_length=1, max_length=32)
    production: Production | None = Field(None, exclude_if=lambda v: v is None)
    parallelism: int = Field(default=2, ge=1, le=4)

    @field_validator("tasks")
    @classmethod
    def stable_elements(cls, tasks, info: ValidationInfo):
        if request := info.data.get("request_id"):
            return tuple(
                _stable_ids(t, request, t.id)
                if isinstance(t.action, Edit) and t.action.treatment
                else t
                for t in tasks
            )
        return tasks

    @model_validator(mode="after")
    def validate_graph(self):
        nodes = {t.id: t for t in self.tasks}
        if len(nodes) != len(self.tasks):
            raise ValueError("Task IDs must be unique.")
        graph = TopologicalSorter()
        for task in self.tasks:
            if (
                len(set(task.needs)) != len(task.needs)
                or set(task.needs) - nodes.keys()
            ):
                raise ValueError(f"{task.id} has duplicate or unknown dependencies.")
            graph.add(task.id, *task.needs)
        try:
            order = tuple(graph.static_order())
        except CycleError as error:
            raise ValueError("Workflow dependencies contain a cycle.") from error
        if self.production:
            if self.tasks != production_tasks(self.production):
                raise ValueError(
                    "Production tasks must match the approved delegation graph."
                )
            return self
        if any(isinstance(t.action, Delegate) for t in self.tasks):
            raise ValueError("Agent tasks require a production definition.")
        prior_edit = None
        for key in order:
            task = nodes[key]
            kind = task.action.kind
            inputs = [nodes[n].action.kind for n in task.needs]
            if kind == "edit":
                # Multiple branches can supply cuts, but project writes form one chain.
                edits = [n for n in task.needs if nodes[n].action.kind == "edit"]
                valid = (
                    edits == ([prior_edit] if prior_edit else [])
                    and set(inputs) <= {"select", "edit"}
                    and ("select" in inputs or task.action.treatment is not None)
                )
                prior_edit = key
            elif kind == "model":
                if task.action.capability in MEDIA:
                    valid = inputs == ([] if task.action.asset_id else ["import"]) and (
                        task.action.capability != "vision" or bool(task.action.asset_id)
                    )
                else:
                    valid = not inputs
            elif kind == "select":
                valid = inputs in (["analyze"], ["media_index"])
            elif kind == "render":
                valid = inputs in ([], ["edit"])
            else:
                valid = (
                    inputs
                    == {
                        "import": [],
                        "generate": [],
                        "analyze": ["import"],
                        "media_index": ["import"],
                        "clip_speech": ["import"],
                        "export": ["render"],
                    }[kind]
                )
            if not valid:
                raise ValueError(f"Invalid dependencies for {key} ({kind}).")
        if prior_edit and any(
            t.action.kind == "render" and t.needs != (prior_edit,) for t in self.tasks
        ):
            raise ValueError("Render the last edit in the chain.")
        return self


class Source(SchemaV1):
    kind: Literal["import"] = "import"
    asset_id: UUID
    duration_us: Duration
    sha256: Digest
    has_audio: bool


class Analysis(SchemaV1):
    kind: Literal["analyze"] = "analyze"
    source: Source
    activity_us: Timestamp | None = None
    exposure: float | None = None


class Selection(SchemaV1):
    kind: Literal["select"] = "select"
    source: Source
    start_us: Timestamp
    end_us: Duration


class Timeline(SchemaV1):
    kind: Literal["edit"] = "edit"
    revision: Timestamp


class Video(SchemaV1):
    kind: Literal["render", "export"]
    revision: Timestamp
    job_id: UUID
    input_hash: Digest
    sha256: Digest
    size: int


Artifact = Annotated[
    Source
    | Analysis
    | Selection
    | Timeline
    | Video
    | Completion
    | SceneResult
    | Receipt
    | Indexed
    | Dialogue,
    Field(discriminator="kind"),
]


class TaskState(BaseModel):
    model_config = ConfigDict(validate_assignment=True)
    status: Literal[
        "pending", "approval", "running", "retry", "succeeded", "failed", "cancelled"
    ] = "pending"
    attempts: int = 0
    failures: int = 0
    approved: bool = False
    model_grant: Digest | None = None
    progress: int = 0
    message: str = ""
    retry_at: float = 0
    cached: bool = False
    artifact: Artifact | None = None


class Run(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    project_id: UUID
    workflow: Workflow
    status: Literal[
        "running",
        "approval",
        "pausing",
        "paused",
        "cancelling",
        "cancelled",
        "interrupted",
        "failed",
        "succeeded",
    ] = "running"
    tasks: dict[str, TaskState]
    created_at: float
    updated_at: float
    cursor: int = 0

    def reasoning_facts(self, task: Task) -> str:
        """Project only numeric measurements and fixed choices onto a model edge."""
        facts = []
        for key in task.needs:
            item = self.tasks[key].artifact
            if item is None:
                raise InvalidEdit("Wait for the delegated inputs to finish.")
            if isinstance(item, Source):
                facts.append(f"Video {item.duration_us} µs, audio {item.has_audio}")
            elif isinstance(item, Analysis):
                facts.append(
                    f"Activity onset {item.activity_us} µs, exposure {item.exposure}"
                )
            elif isinstance(item, Receipt):
                data = item.output
                match data.role:
                    case "planning":
                        facts.append(
                            f"Target {data.brief.duration_us} µs, {data.brief.format.aspect}, {data.brief.pace}"
                        )
                    case "media":
                        facts.extend(
                            f"Video {c.duration_us} µs, cue {c.anchor_us} µs, audio {c.has_audio}"
                            for c in data.cues
                        )
                    case "story":
                        facts.append(
                            f"Beat lengths in µs {[b.duration_us for b in data.beats]}"
                        )
                    case "editing":
                        facts.append(
                            f"Shot lengths in µs {[s.end_us - s.start_us for s in data.shots]}"
                        )
                    case "audio":
                        facts.append(f"Sources with audio {data.audible_sources}")
                    case "visual":
                        facts.append(
                            f"Grade {data.preset}, title length {len(data.title or '')}"
                        )
                    case "inspection":
                        facts.append(
                            f"Preview {data.report.duration_us} µs, {len(data.report.findings)} findings"
                        )
        return ". ".join(facts)


class Summary(BaseModel):
    id: UUID
    name: str
    status: str
    updated_at: float


class Event(BaseModel):
    cursor: int
    time: float
    task_id: str | None
    status: str
    progress: int
    message: str


Command = Literal["pause", "resume", "cancel"]
