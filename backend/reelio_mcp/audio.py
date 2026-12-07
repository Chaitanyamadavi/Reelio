from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from reelio_api.audio import AnalysisKind, AnalysisPage, AudioState, SoundEffect
from reelio_core.audio import (
    AddAudio,
    AudioOperation,
    DeleteAudio,
    EditAudio,
    SetDucking,
    SoundDesign,
    TrackSettings,
)
from reelio_core.audio_models import (
    AudioClip,
    AudioRole,
    Ducking,
    Enhancement,
    Gain,
    Sound,
)
from reelio_core.cut import TimelineState
from reelio_core.schema import Duration, Timestamp

from .client import ReelioClient

PageSize = Annotated[int, Field(ge=1, le=200)]
Offset = Annotated[int, Field(ge=0, le=10000)]


class AudioReceipt(BaseModel):
    revision: int
    track_ids: list[UUID]
    clip_count: int


class AudioTrackSummary(BaseModel):
    id: UUID
    name: str
    role: AudioRole
    gain_db: float
    mute: bool
    solo: bool
    clip_count: int


class AudioMixPage(BaseModel):
    revision: int
    tracks: list[AudioTrackSummary]
    source_gain_db: float
    source_mute: bool
    source_solo: bool
    source_enhancement: Enhancement
    ducking: Ducking | None
    clips: list[AudioClip] | None = None
    next_offset: int | None = None


def register_audio_tools(
    server: FastMCP, api: Callable[[Context], ReelioClient]
) -> None:
    async def edit(
        ctx: Context, project_id: UUID, revision: int, command: AudioOperation
    ) -> AudioReceipt:
        state = await api(ctx).request(
            TimelineState,
            "POST",
            f"/{project_id}/audio/edits",
            json={
                "revision": revision,
                "edit": command.model_dump(mode="json", exclude_unset=True),
            },
        )
        tracks = state.timeline.audio.tracks if state.timeline.audio else ()
        return AudioReceipt(
            revision=state.revision,
            track_ids=[track.id for track in tracks],
            clip_count=sum(len(track.clips) for track in tracks),
        )

    async def analysis(ctx, project_id, asset_id, kind, offset, limit) -> AnalysisPage:
        return await api(ctx).request(
            AnalysisPage,
            "GET",
            f"/{project_id}/audio/analysis/{asset_id}",
            params={"kind": kind, "offset": offset, "limit": limit},
            deadline=100,
            timeout=95,
        )

    @server.tool()
    async def get_audio_mix(
        ctx: Context,
        project_id: UUID,
        track_id: UUID | None = None,
        offset: Offset = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 15,
    ) -> AudioMixPage:
        """Read source controls, ducking and track summaries. Supply a track ID to page through its clips."""
        state = await api(ctx).request(AudioState, "GET", f"/{project_id}/audio")
        mix = state.mix
        page = AudioMixPage(
            revision=state.revision,
            tracks=[
                AudioTrackSummary(
                    id=track.id,
                    role=track.role,
                    name=track.name,
                    gain_db=track.gain_db,
                    mute=track.mute,
                    solo=track.solo,
                    clip_count=len(track.clips),
                )
                for track in mix.tracks
            ],
            source_gain_db=mix.source_gain_db,
            source_mute=mix.source_mute,
            source_solo=mix.source_solo,
            source_enhancement=mix.source_enhancement,
            ducking=mix.ducking,
        )
        if track_id is not None:
            track = next((item for item in mix.tracks if item.id == track_id), None)
            if track is None:
                raise ToolError("Audio track not found.")
            page.clips = list(track.clips[offset : offset + limit])
            page.next_offset = (
                offset + limit if offset + limit < len(track.clips) else None
            )
        return page

    @server.tool()
    async def get_audio_analysis(
        ctx: Context,
        project_id: UUID,
        asset_id: UUID,
        kind: AnalysisKind = "summary",
        offset: Offset = 0,
        limit: PageSize = 50,
    ) -> AnalysisPage:
        """Get source-relative audio events or a small waveform envelope. Activity indicates audible signal, with no speech classification."""
        return await analysis(ctx, project_id, asset_id, kind, offset, limit)

    @server.tool()
    async def detect_beats(
        ctx: Context,
        project_id: UUID,
        asset_id: UUID,
        offset: Offset = 0,
        limit: PageSize = 50,
    ) -> AnalysisPage:
        """Return source-relative beat candidates from regularly recurring onsets."""
        return await analysis(ctx, project_id, asset_id, "beats", offset, limit)

    @server.tool()
    async def detect_silence(
        ctx: Context,
        project_id: UUID,
        asset_id: UUID,
        offset: Offset = 0,
        limit: PageSize = 50,
    ) -> AnalysisPage:
        """Find quiet source intervals of at least 300ms."""
        return await analysis(ctx, project_id, asset_id, "silence", offset, limit)

    @server.tool()
    async def edit_audio_timeline(
        ctx: Context, project_id: UUID, revision: Timestamp, command: AudioOperation
    ) -> AudioReceipt:
        """Apply an atomic audio edit such as create track, split, detach source audio or change enhancement parameters."""
        return await edit(ctx, project_id, revision, command)

    @server.tool()
    async def add_audio_clip(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        asset_id: UUID,
        start_us: Timestamp = 0,
        track_id: UUID | None = None,
        role: AudioRole = "music",
        source_start_us: Timestamp = 0,
        source_end_us: Duration | None = None,
        loop_duration_us: Duration | None = None,
        gain_db: Gain = 0,
    ) -> AudioReceipt:
        """Place imported audio or a video's audio stream. Omit track_id to create a track with the chosen role."""
        return await edit(
            ctx,
            project_id,
            revision,
            AddAudio(
                operation="add_clip",
                asset_id=asset_id,
                track_id=track_id,
                role=role,
                start_us=start_us,
                source_start_us=source_start_us,
                source_end_us=source_end_us,
                loop_duration_us=loop_duration_us,
                gain_db=gain_db,
            ),
        )

    @server.tool()
    async def edit_audio_clip(
        ctx: Context, project_id: UUID, revision: Timestamp, changes: EditAudio
    ) -> AudioReceipt:
        """Trim or move the clip, set gain keyframes, change looping or enable enhancement. Use operation edit_clip."""
        return await edit(ctx, project_id, revision, changes)

    @server.tool()
    async def delete_audio_clip(
        ctx: Context, project_id: UUID, revision: Timestamp, clip_id: UUID
    ) -> AudioReceipt:
        """Delete a clip while keeping the original media and other placements."""
        return await edit(
            ctx,
            project_id,
            revision,
            DeleteAudio(operation="delete_clip", clip_id=clip_id),
        )

    @server.tool()
    async def set_track_volume(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        track_id: UUID,
        gain_db: Gain,
        mute: bool | None = None,
        solo: bool | None = None,
    ) -> AudioReceipt:
        """Set a track's gain in dB, mute and solo settings."""
        return await edit(
            ctx,
            project_id,
            revision,
            TrackSettings(
                operation="track_settings",
                track_id=track_id,
                gain_db=gain_db,
                mute=mute,
                solo=solo,
            ),
        )

    @server.tool()
    async def apply_audio_fade(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        fade_in_us: Timestamp = 0,
        fade_out_us: Timestamp = 0,
    ) -> AudioReceipt:
        """Set fades in microseconds, with zero disabling the corresponding fade."""
        return await edit(
            ctx,
            project_id,
            revision,
            EditAudio(
                operation="edit_clip",
                clip_id=clip_id,
                fade_in_us=fade_in_us,
                fade_out_us=fade_out_us,
            ),
        )

    @server.tool()
    async def normalize_audio(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        normalize: bool = True,
        denoise: bool = False,
        compress: bool = False,
    ) -> AudioReceipt:
        """Set EBU R128 loudness normalization, denoising and compression for the chosen clip."""
        return await edit(
            ctx,
            project_id,
            revision,
            EditAudio(
                operation="edit_clip",
                clip_id=clip_id,
                enhancement=Enhancement(
                    normalize=normalize, denoise=denoise, compress=compress
                ),
            ),
        )

    @server.tool()
    async def configure_audio_ducking(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        configuration: Ducking | None = None,
    ) -> AudioReceipt:
        """Configure automatic music ducking. An absent dialogue track selects source sound. Omit configuration to disable."""
        return await edit(
            ctx,
            project_id,
            revision,
            SetDucking(operation="ducking", configuration=configuration),
        )

    @server.tool()
    async def list_sound_effects(ctx: Context) -> list[SoundEffect]:
        """List Reelio's original procedural sound effects with their durations."""
        return await api(ctx).request(
            list[SoundEffect], "GET", "/api/audio/sounds", base=""
        )

    @server.tool()
    async def add_sound_effect(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        sound: Sound,
        start_us: Timestamp,
        track_id: UUID | None = None,
        gain_db: Gain = -13,
    ) -> AudioReceipt:
        """Place a built-in effect at a timeline timestamp."""
        return await edit(
            ctx,
            project_id,
            revision,
            AddAudio(
                operation="add_clip",
                track_id=track_id,
                role="effects",
                sound=sound,
                start_us=start_us,
                gain_db=gain_db,
            ),
        )

    @server.tool()
    async def apply_sound_design(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        minimum_spacing_us: Annotated[int, Field(ge=50_000, le=3_000_000)] = 450_000,
        max_effects: Annotated[int, Field(ge=1, le=40)] = 16,
        gain_db: Gain = -13,
    ) -> AudioReceipt:
        """Place sparse sound accents at existing motion starts and picture transitions in one undoable edit."""
        return await edit(
            ctx,
            project_id,
            revision,
            SoundDesign(
                operation="sound_design",
                minimum_spacing_us=minimum_spacing_us,
                max_effects=max_effects,
                gain_db=gain_db,
            ),
        )
