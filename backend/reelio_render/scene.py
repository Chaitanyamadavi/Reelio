from math import ceil
from uuid import UUID, uuid5

from pydantic import BaseModel, ValidationError

from reelio_core.audio_models import AudioClip, AudioMix, AudioTrack
from reelio_core.errors import UnsupportedExport
from reelio_core.models import Project
from reelio_core.scene_models import Brand, Scene


class SceneVideo(BaseModel):
    asset_id: UUID
    filename: str
    start_us: int
    duration_us: int


def scene_videos(project: Project) -> dict[UUID, SceneVideo]:
    assets = {item.id: item for item in project.assets}
    videos = {}
    for scene in project.timeline.scenes:
        extent = scene.content_duration_us or scene.duration_us
        for layer in scene.layers:
            asset = assets.get(layer.asset_id)
            if asset is None or asset.kind != "video":
                continue
            start = max(layer.start_us, scene.content_offset_us)
            end = min(
                layer.end_us or extent, scene.content_offset_us + scene.duration_us
            )
            if end <= start:
                continue
            source_end = layer.source_end_us or asset.duration_us
            requested = layer.source_start_us + start - layer.start_us
            rate = asset.frame_rate or project.settings.frame_rate
            source_frame = ceil(1_000_000 * rate.denominator / rate.numerator)
            if source_end - requested < source_frame:
                # The right part of a split can begin in the held tail. Decode
                # the final source frame instead of seeking beyond the stream.
                offset = max(0, source_end - source_frame)
                duration = 1
            else:
                offset = requested
                duration = min(source_end - offset, end - start)
            if duration > 120_000_000:
                raise UnsupportedExport(
                    "A scene video layer can play up to two minutes. Split the scene to use a longer recording."
                )
            videos[layer.id] = SceneVideo(
                asset_id=asset.id,
                filename=f"scene-{layer.id.hex}.mp4",
                start_us=offset,
                duration_us=duration,
            )
    return videos


def scene_images(scenes: tuple[Scene, ...], image_ids: set[UUID]) -> set[UUID]:
    return {
        asset_id
        for scene in scenes
        for layer in scene.layers
        for asset_id in (
            layer.asset_id,
            layer.motion.properties.image_asset_id if layer.motion else None,
        )
        if asset_id in image_ids
    }


def scene_mix(project: Project) -> AudioMix | None:
    mix = project.timeline.audio
    assets = {item.id: item for item in project.assets}
    generated: list[AudioTrack] = []
    for scene in project.timeline.scenes:
        extent = scene.content_duration_us or scene.duration_us
        for layer in scene.layers:
            if layer.kind != "audio":
                continue
            asset = assets[layer.asset_id]
            left = max(layer.start_us, scene.content_offset_us)
            right = min(
                layer.end_us or extent, scene.content_offset_us + scene.duration_us
            )
            start = layer.source_start_us + left - layer.start_us
            end = min(layer.source_end_us or asset.duration_us, start + right - left)
            if start >= end:
                continue
            clip = AudioClip(
                id=uuid5(scene.id, str(layer.id)),
                asset_id=layer.asset_id,
                timeline_start_us=scene.start_us + left - scene.content_offset_us,
                source_start_us=start,
                source_end_us=end,
                gain_db=layer.gain_db,
            )
            for index, track in enumerate(generated):
                if (
                    track.role == layer.audio_role
                    and len(track.clips) < 100
                    and all(
                        item.end <= clip.timeline_start_us
                        or clip.end <= item.timeline_start_us
                        for item in track.clips
                    )
                ):
                    generated[index] = track.model_copy(
                        update={"clips": (*track.clips, clip)}
                    )
                    break
            else:
                generated.append(
                    AudioTrack(
                        name=f"Scene {layer.audio_role}",
                        role=layer.audio_role,
                        clips=(clip,),
                    )
                )
    if not generated:
        return mix
    mix = mix or AudioMix()
    try:
        return AudioMix.model_validate(
            {**dict(mix), "tracks": (*mix.tracks, *generated)}
        )
    except ValidationError as error:
        raise UnsupportedExport(
            "Scene audio exceeds the Audio Engine's track or clip budget."
        ) from error


def render_brand(project: Project) -> Brand:
    return project.timeline.brand or Brand()
