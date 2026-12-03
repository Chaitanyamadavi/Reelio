from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

import httpx
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ContentBlock, Tool
from pydantic import BaseModel, Field, StringConstraints

from reelio_core.cut import (
    AddClip,
    CutBatch,
    CutOperation,
    DeleteClip,
    HistoryAction,
    MoveClip,
    SplitClip,
    TimelineState,
    TrimClip,
)
from reelio_core.models import (
    Duration,
    MediaAsset,
    MediaKind,
    Name,
    Project,
    ProjectSettings,
    ProjectSummary,
    Timestamp,
)
from reelio_core.store import ProjectSnapshot
from reelio_render.jobs import ExportStatus

from .client import PROJECTS_PATH, ReelioClient, loopback_origin

Offset = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=100)]
SourcePath = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class ProjectItem(BaseModel):
    id: UUID
    name: str


class ProjectPage(BaseModel):
    projects: list[ProjectItem]
    next_offset: int | None = None


class MediaItem(BaseModel):
    id: UUID
    filename: str
    kind: MediaKind
    duration_us: int | None


class ProjectInfo(ProjectItem):
    revision: int
    asset_count: int
    track_count: int
    settings: ProjectSettings | None = None
    assets: list[MediaItem] | None = None
    next_offset: int | None = None


class TrackItem(BaseModel):
    id: UUID
    name: str
    clip_count: int


class ClipItem(BaseModel):
    id: UUID
    track_id: UUID
    asset_id: UUID
    source_start_us: int
    source_end_us: int
    timeline_start_us: int


class TimelineReceipt(BaseModel):
    revision: int
    can_undo: bool
    can_redo: bool
    track_count: int
    clip_count: int
    created_clip_ids: list[UUID] | None = None


class TimelinePage(TimelineReceipt):
    tracks: list[TrackItem] | None = None
    clips: list[ClipItem] | None = None
    next_offset: int | None = None


class ExportInfo(ExportStatus):
    video_url: str | None = None


def _page[T](items: list[T], offset: int, limit: int) -> tuple[list[T], int | None]:
    stop = offset + limit
    return items[offset:stop], stop if stop < len(items) else None


def _media(asset: MediaAsset) -> MediaItem:
    return MediaItem(
        id=asset.id,
        filename=asset.filename,
        kind=asset.kind,
        duration_us=asset.duration_us,
    )


def _project(
    snapshot: ProjectSnapshot, include_assets: bool, offset: int, limit: int
) -> ProjectInfo:
    project = snapshot.project
    info = ProjectInfo(
        id=project.id,
        name=project.name,
        revision=snapshot.revision,
        asset_count=len(project.assets),
        track_count=len(project.timeline.tracks),
    )
    if include_assets:
        assets, next_offset = _page(list(project.assets), offset, limit)
        info.settings = project.settings
        info.assets = [_media(asset) for asset in assets]
        info.next_offset = next_offset
    return info


def _receipt(
    state: TimelineState, candidate_ids: tuple[UUID, ...] = ()
) -> TimelineReceipt:
    tracks = state.timeline.tracks
    remaining = (
        {clip.id for track in tracks for clip in track.clips}
        if candidate_ids
        else set()
    )
    return TimelineReceipt(
        revision=state.revision,
        can_undo=state.can_undo,
        can_redo=state.can_redo,
        track_count=len(tracks),
        clip_count=sum(len(track.clips) for track in tracks),
        created_clip_ids=[
            clip_id for clip_id in dict.fromkeys(candidate_ids) if clip_id in remaining
        ]
        or None,
    )


def _api(ctx: Context) -> ReelioClient:
    return ctx.request_context.lifespan_context


async def _edit(
    ctx: Context, project_id: UUID, revision: int, edit: CutOperation | HistoryAction
) -> TimelineReceipt:
    path = f"/{project_id}/timeline"
    body = {"revision": revision}
    created = ()
    if isinstance(edit, str):
        path += f"/{edit}"
    else:
        path += "/edits"
        body["edit"] = edit.model_dump(mode="json")
        if isinstance(edit, AddClip) and edit.clip_id is not None:
            created = (edit.clip_id,)
        elif isinstance(edit, SplitClip) and edit.right_clip_id is not None:
            created = (edit.right_clip_id,)
    return _receipt(
        await _api(ctx).request(TimelineState, "POST", path, json=body), created
    )


class ReelioMCP(FastMCP):
    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        return [
            tool.model_copy(
                update={
                    "inputSchema": {**tool.inputSchema, "additionalProperties": False}
                }
            )
            for tool in tools
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[ContentBlock] | dict[str, Any]:
        for tool in await super().list_tools():
            if (
                tool.name == name
                and arguments.keys() - tool.inputSchema["properties"].keys()
            ):
                raise ToolError(
                    "Unexpected tool parameter. Check the tool's input schema."
                )
        return await super().call_tool(name, arguments)


def create_server(api_url: str, media_roots: tuple[Path, ...] = ()) -> FastMCP:
    origin = loopback_origin(api_url)

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[ReelioClient]:
        async with httpx.AsyncClient(
            base_url=origin,
            timeout=httpx.Timeout(10, connect=3),
            trust_env=False,
            follow_redirects=False,
        ) as http:
            yield ReelioClient(http, media_roots)

    server = ReelioMCP(
        "Reelio",
        instructions=(
            "Operate Reelio's local projects. Use project UUIDs and integer microseconds. "
            "Read the current revision before editing. Group dependent edits with batch_edit "
            "and choose UUIDs for new clips when later commands need them. "
            "Exports run in the Reelio API and return a job ID for status checks."
        ),
        lifespan=lifespan,
    )

    @server.tool()
    async def list_projects(
        ctx: Context, offset: Offset = 0, limit: PageSize = 25
    ) -> ProjectPage:
        """List project IDs and names, most recently modified first. Follow next_offset to continue."""
        projects = await _api(ctx).request(list[ProjectSummary], "GET")
        page, next_offset = _page(projects, offset, limit)
        return ProjectPage(
            projects=[
                ProjectItem(id=project.id, name=project.name) for project in page
            ],
            next_offset=next_offset,
        )

    @server.tool()
    async def create_project(
        ctx: Context, name: Name, settings: ProjectSettings | None = None
    ) -> ProjectInfo:
        """Create an empty project. Optionally set output resolution and rational frame rate."""
        body: dict[str, object] = {"name": name}
        if settings is not None:
            body["settings"] = settings.model_dump(mode="json")
        project = await _api(ctx).request(Project, "POST", json=body)
        return _project(ProjectSnapshot(project=project, revision=0), False, 0, 25)

    @server.tool()
    async def get_project(
        ctx: Context,
        project_id: UUID,
        include_assets: bool = False,
        offset: Offset = 0,
        limit: PageSize = 25,
    ) -> ProjectInfo:
        """Get project counts and revision. Set include_assets for output settings and a page of media IDs."""
        snapshot = await _api(ctx).request(
            ProjectSnapshot, "GET", f"/{project_id}/snapshot"
        )
        return _project(snapshot, include_assets, offset, limit)

    @server.tool()
    async def import_media(
        ctx: Context, project_id: UUID, source_path: SourcePath
    ) -> MediaItem:
        """Copy a local media file from an authorized import directory. Supply its absolute path."""
        return _media(await _api(ctx).import_file(project_id, source_path))

    @server.tool()
    async def get_media_metadata(
        ctx: Context, project_id: UUID, asset_id: UUID
    ) -> MediaAsset:
        """Get one imported asset's duration, dimensions, frame rate, codecs, and audio availability."""
        return await _api(ctx).request(
            MediaAsset, "GET", f"/{project_id}/assets/{asset_id}"
        )

    @server.tool()
    async def get_timeline(
        ctx: Context,
        project_id: UUID,
        include_clips: bool = False,
        track_id: UUID | None = None,
        offset: Offset = 0,
        limit: PageSize = 25,
    ) -> TimelinePage:
        """Get revision, history flags, and track summaries. Set include_clips for a page of clip IDs and timings."""
        state = await _api(ctx).request(
            TimelineState, "GET", f"/{project_id}/timeline/state"
        )
        tracks = [
            track
            for track in state.timeline.tracks
            if track_id is None or track.id == track_id
        ]
        if track_id is not None and not tracks:
            raise ToolError("The track does not exist on this timeline.")
        summary = TimelinePage(**_receipt(state).model_dump())
        if include_clips:
            page, summary.next_offset = _page(
                [(track.id, clip) for track in tracks for clip in track.clips],
                offset,
                limit,
            )
            summary.clips = [
                ClipItem(
                    id=clip.id,
                    track_id=parent_id,
                    asset_id=clip.asset_id,
                    source_start_us=clip.source_start_us,
                    source_end_us=clip.source_end_us,
                    timeline_start_us=clip.timeline_start_us,
                )
                for parent_id, clip in page
            ]
        else:
            page, summary.next_offset = _page(tracks, offset, limit)
            summary.tracks = [
                TrackItem(id=track.id, name=track.name, clip_count=len(track.clips))
                for track in page
            ]
        return summary

    @server.tool()
    async def add_clip(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        asset_id: UUID,
        track_id: UUID | None = None,
        new_track_name: Name | None = None,
        timeline_start_us: Timestamp | None = None,
        source_start_us: Timestamp = 0,
        source_end_us: Duration | None = None,
    ) -> TimelineReceipt:
        """Add imported media. Defaults to appending on the first track. For a still, supply a hold duration."""
        return await _edit(
            ctx,
            project_id,
            revision,
            AddClip(
                asset_id=asset_id,
                clip_id=uuid4(),
                track_id=track_id,
                new_track_name=new_track_name,
                timeline_start_us=timeline_start_us,
                source_start_us=source_start_us,
                source_end_us=source_end_us,
            ),
        )

    @server.tool()
    async def trim_clip(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        source_start_us: Timestamp,
        source_end_us: Duration,
    ) -> TimelineReceipt:
        """Set the source range in microseconds. The source end is exclusive and the timeline start stays fixed."""
        return await _edit(
            ctx,
            project_id,
            revision,
            TrimClip(
                clip_id=clip_id,
                source_start_us=source_start_us,
                source_end_us=source_end_us,
            ),
        )

    @server.tool()
    async def split_clip(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        timeline_time_us: Timestamp,
    ) -> TimelineReceipt:
        """Split strictly inside a clip at an absolute timeline timestamp. Return the new right clip ID."""
        return await _edit(
            ctx,
            project_id,
            revision,
            SplitClip(
                clip_id=clip_id,
                timeline_time_us=timeline_time_us,
                right_clip_id=uuid4(),
            ),
        )

    @server.tool()
    async def move_clip(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        timeline_start_us: Timestamp,
        track_id: UUID | None = None,
    ) -> TimelineReceipt:
        """Move a clip to a new timeline start and optionally an existing track. Keep its source range."""
        return await _edit(
            ctx,
            project_id,
            revision,
            MoveClip(
                clip_id=clip_id,
                timeline_start_us=timeline_start_us,
                track_id=track_id,
            ),
        )

    @server.tool()
    async def delete_clip(
        ctx: Context, project_id: UUID, revision: Timestamp, clip_id: UUID
    ) -> TimelineReceipt:
        """Remove a timeline clip and leave a gap. The imported media remains available."""
        return await _edit(ctx, project_id, revision, DeleteClip(clip_id=clip_id))

    @server.tool()
    async def ripple_delete(
        ctx: Context, project_id: UUID, revision: Timestamp, clip_id: UUID
    ) -> TimelineReceipt:
        """Remove a clip and shift later clips on that track left by the removed duration."""
        return await _edit(
            ctx,
            project_id,
            revision,
            DeleteClip(operation="ripple_delete", clip_id=clip_id),
        )

    @server.tool()
    async def undo(
        ctx: Context, project_id: UUID, revision: Timestamp
    ) -> TimelineReceipt:
        """Undo the latest timeline edit or batch. Media imports are preserved."""
        return await _edit(ctx, project_id, revision, "undo")

    @server.tool()
    async def redo(
        ctx: Context, project_id: UUID, revision: Timestamp
    ) -> TimelineReceipt:
        """Reapply the next undone timeline edit or batch."""
        return await _edit(ctx, project_id, revision, "redo")

    @server.tool()
    async def batch_edit(
        ctx: Context, project_id: UUID, revision: Timestamp, edits: CutBatch
    ) -> TimelineReceipt:
        """Apply 1–50 ordered Cut commands atomically as one undo step. For references within a batch, set an add's clip_id or a split's right_clip_id."""
        commands = []
        created = []
        for edit in edits:
            if isinstance(edit, AddClip):
                new_id = edit.clip_id or uuid4()
                edit = edit.model_copy(update={"clip_id": new_id})
                created.append(new_id)
            elif isinstance(edit, SplitClip):
                new_id = edit.right_clip_id or uuid4()
                edit = edit.model_copy(update={"right_clip_id": new_id})
                created.append(new_id)
            commands.append(edit.model_dump(mode="json"))
        state = await _api(ctx).request(
            TimelineState,
            "POST",
            f"/{project_id}/timeline/batch",
            json={
                "revision": revision,
                "edits": commands,
            },
        )
        return _receipt(state, tuple(created))

    @server.tool()
    async def export_video(
        ctx: Context, project_id: UUID, revision: Timestamp
    ) -> ExportInfo:
        """Submit a background MP4 export of this revision. Returns a job ID, without video bytes."""
        job = await _api(ctx).request(
            ExportStatus, "POST", f"/{project_id}/exports", json={"revision": revision}
        )
        return ExportInfo(**job.model_dump())

    @server.tool()
    async def get_export_status(
        ctx: Context, project_id: UUID, job_id: UUID | None = None
    ) -> ExportInfo:
        """Get export status, a local playback URL when ready, or the failure reason. Omit job_id for the latest retained job."""
        path = f"/{project_id}/exports" + (f"/{job_id}" if job_id is not None else "")
        job = await _api(ctx).request(ExportStatus, "GET", path)
        video_url = (
            f"{origin}{PROJECTS_PATH}/{project_id}/exports/{job.id}/video"
            if job.status == "succeeded"
            else None
        )
        return ExportInfo(**job.model_dump(), video_url=video_url)

    return server
