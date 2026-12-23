"""Reference analysis and the local, project-independent recipe library."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field

from reelio_clipping.learning import Category, Learned, TechniqueTemplate, learn
from reelio_clipping.library import (
    Compatibility,
    Library,
    SavedTemplate,
    SaveTemplate,
    compatibility,
)
from reelio_clipping.templates import ApplyLook, Look
from reelio_core.cut import TimelineState
from reelio_core.errors import InvalidEdit
from reelio_core.models import Filename, ProjectSettings
from reelio_core.schema import SchemaV1, Timestamp
from reelio_core.store import ProjectStore
from reelio_director.models import ReferenceRequest

from .clipping import _asset, apply_project_template
from .projects import Store, import_asset

router = APIRouter(tags=["template library"])
LIBRARY = "/api/clipping/library"
PROJECT = "/api/projects/{project_id}/clipping/library"


@router.post(LIBRARY + "/analyze")
async def upload_reference(
    request: Request,
    projects: Store,
    filename: Annotated[Filename, Query()],
    category: Category = "Custom",
    start_us: Annotated[int, Query(ge=0, le=2**53 - 1)] = 0,
    sample_us: Annotated[int, Query(ge=1_000_000, le=120_000_000)] = 60_000_000,
) -> Learned:
    # Upload into an isolated disposable store. Nothing is added to the user's project.
    with TemporaryDirectory(prefix="reelio-reference-") as work:
        temp = ProjectStore(Path(work), projects.ffprobe)
        parent = temp.create("Reference", ProjectSettings())
        asset = await import_asset(parent.id, filename, request, temp)
        body = ReferenceRequest(
            asset_id=asset.id,
            start_us=start_us,
            sample_us=sample_us,
            mode="performance",
        )
        return await to_thread.run_sync(
            learn, asset, temp.media_path(parent.id, asset.id), body, category
        )


@router.post(PROJECT + "/analyze")
def analyze_asset(
    project_id: UUID,
    body: ReferenceRequest,
    projects: Store,
    category: Category = "Custom",
) -> Learned:
    asset = _asset(projects, project_id, body.asset_id)
    return learn(asset, projects.media_path(project_id, asset.id), body, category)


@router.post(LIBRARY + "/check")
def validate_file(body: TechniqueTemplate) -> TechniqueTemplate:
    return body


@router.get(LIBRARY)
def catalog(projects: Store) -> list[SavedTemplate]:
    return Library(projects).latest()


@router.post(LIBRARY, status_code=201)
def save_template(body: SaveTemplate, projects: Store) -> SavedTemplate:
    return Library(projects).save(body)


@router.get(LIBRARY + "/{key}")
def history(key: UUID, projects: Store) -> list[int]:
    return Library(projects).versions(key)


@router.get(LIBRARY + "/{key}/{version}")
def export_template(key: UUID, version: int, projects: Store) -> TechniqueTemplate:
    return Library(projects).get(key, version).template


@router.get(LIBRARY + "/{key}/{version}/preview")
def template_video(key: UUID, version: int, projects: Store) -> FileResponse:
    library = Library(projects)
    library.get(key, version)
    return FileResponse(
        library.root / str(key) / str(version) / "preview.mp4",
        media_type="video/mp4",
        headers={"Cache-Control": "private, max-age=86400, immutable"},
    )


@router.post(PROJECT + "/validate/{asset_id}")
def validate_source(
    project_id: UUID, asset_id: UUID, body: TechniqueTemplate, projects: Store
) -> Compatibility:
    return compatibility(_asset(projects, project_id, asset_id), body)


class ApplyVersion(SchemaV1):
    revision: Timestamp
    id: UUID
    version: int = Field(strict=True, ge=1)


@router.put(PROJECT)
def apply_version(
    project_id: UUID, body: ApplyVersion, projects: Store
) -> TimelineState:
    entry = Library(projects).get(body.id, body.version)
    timeline = projects.export_snapshot(project_id, body.revision).timeline
    if not timeline.tracks or not timeline.tracks[0].clips:
        raise InvalidEdit("Add footage to the primary video track.")
    for asset_id in {clip.asset_id for clip in timeline.tracks[0].clips}:
        check = validate_source(project_id, asset_id, entry.template, projects)
        if not check.compatible:
            raise InvalidEdit(check.errors[0])
    return apply_project_template(
        project_id,
        ApplyLook(
            revision=body.revision,
            look=Look(template_id="clean-captions", recipe=entry.recipe()),
        ),
        projects,
    )
