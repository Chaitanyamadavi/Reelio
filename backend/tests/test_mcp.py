import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from reelio_core.visual import COLOR_PRESETS
from reelio_mcp.client import loopback_origin

BACKEND = Path(__file__).resolve().parents[1]
TOOL_NAMES = {
    "analyze_media",
    "search_media",
    "start_production",
    "start_workflow",
    "list_workflows",
    "get_workflow",
    "control_workflow",
    "get_workflow_events",
    "create_director_session",
    "list_director_sessions",
    "get_director_session",
    "update_creative_brief",
    "get_project_context",
    "list_director_skills",
    "get_skill_requirements",
    "analyze_reference_style",
    "get_reference_analysis",
    "create_style_profile",
    "list_style_profiles",
    "edit_style_profile",
    "apply_style_profile",
    "create_editing_plan",
    "validate_editing_plan",
    "dry_run_editing_plan",
    "execute_editing_plan",
    "get_plan_status",
    "cancel_editing_plan",
    "resume_editing_plan",
    "revise_editing_plan",
    "approve_plan_stage",
    "inspect_preview",
    "get_quality_report",
    "request_preview_frames",
    "finalize_director_session",
    "get_style_compatibility",
    "compare_reference_style",
    "check_reelio_connection",
    "learn_edit_template",
    "save_edit_template",
    "list_edit_templates",
    "export_edit_template",
    "validate_edit_template",
    "apply_edit_template",
    "list_production_templates",
    "automate_video",
    "apply_project_template",
    "apply_short_templates",
    "validate_edit_recipe",
    "apply_edit_recipe",
    "scout_short_highlights",
    "rank_short_highlights",
    "generate_short_captions",
    "start_clipping_analysis",
    "list_clipping_analyses",
    "get_analysis_status",
    "cancel_clipping_analysis",
    "resume_clipping_analysis",
    "attach_existing_transcript",
    "get_transcript_segments",
    "search_transcript",
    "get_media_analysis_summary",
    "generate_clip_candidates",
    "list_clip_candidates",
    "get_clip_candidate",
    "rank_clip_candidates",
    "update_clip_boundaries",
    "create_custom_clip_candidate",
    "select_clip_candidates",
    "list_clipping_styles",
    "save_clipping_style",
    "apply_clipping_style",
    "create_short_project",
    "generate_shorts_batch",
    "preview_short",
    "list_generated_shorts",
    "export_shorts_batch",
    "get_batch_status",
    "list_shorts_export_history",
    "cancel_batch_job",
    "retry_batch_job",
    "list_scenes",
    "get_scene",
    "create_scene",
    "edit_scene",
    "delete_scene",
    "duplicate_scene",
    "reorder_scenes",
    "add_scene_layer",
    "edit_scene_layer",
    "delete_scene_layer",
    "edit_scene_batch",
    "layout_scene_layers",
    "list_scene_templates",
    "apply_scene_template",
    "set_brand_settings",
    "get_scene_planning",
    "create_device_mockup",
    "plan_battle",
    "save_battle",
    "generate_battle",
    "review_battle",
    "assemble_battle",
    "create_storyboard",
    "edit_storyboard",
    "build_scenes_from_storyboard",
    "apply_scene_skill",
    "preview_scene",
    "analyze_website_brand",
    "capture_website",
    "capture_website_element",
    "record_browser_interactions",
    "get_capture_status",
    "cancel_website_capture",
    "analyze_visuals",
    "auto_color_correct",
    "list_color_presets",
    "apply_color_grade",
    "import_lut",
    "apply_lut",
    "add_visual_effect",
    "edit_visual_effect",
    "delete_visual_effect",
    "list_visual_presets",
    "apply_visual_preset",
    "set_video_background",
    "segment_subject",
    "get_segmentation_status",
    "cancel_segmentation",
    "configure_mask",
    "replace_background",
    "set_element_depth",
    "preview_visual",
    "analyze_subjects",
    "get_tracking_data",
    "cancel_subject_analysis",
    "track_subject",
    "get_camera_effects",
    "set_camera_transform",
    "add_camera_keyframes",
    "edit_camera_keyframes",
    "delete_camera_effect",
    "apply_camera_movement",
    "apply_camera_preset",
    "list_camera_presets",
    "auto_reframe",
    "set_output_aspect_ratio",
    "set_video_canvas",
    "export_aspect_ratios",
    "apply_beat_synced_camera",
    "preview_camera",
    "get_audio_mix",
    "get_audio_analysis",
    "detect_beats",
    "detect_silence",
    "edit_audio_timeline",
    "add_audio_clip",
    "edit_audio_clip",
    "delete_audio_clip",
    "set_track_volume",
    "apply_audio_fade",
    "normalize_audio",
    "configure_audio_ducking",
    "list_sound_effects",
    "add_sound_effect",
    "apply_sound_design",
    "list_projects",
    "create_project",
    "get_project",
    "import_media",
    "get_media_metadata",
    "get_timeline",
    "add_clip",
    "trim_clip",
    "split_clip",
    "move_clip",
    "delete_clip",
    "ripple_delete",
    "undo",
    "redo",
    "batch_edit",
    "export_video",
    "get_export_status",
    "transcribe_media",
    "get_transcription_status",
    "get_transcript",
    "generate_captions",
    "add_text",
    "edit_caption",
    "delete_caption",
    "apply_caption_style",
    "list_editing_skills",
    "apply_editing_skill",
    "cancel_render",
    "list_motion_presets",
    "add_motion_element",
    "edit_motion_element",
    "delete_motion_element",
    "set_keyframes",
    "apply_motion_preset",
    "add_transition",
    "delete_transition",
    "preview_motion",
}


@pytest.fixture(scope="module")
def local_api(tmp_path_factory):
    projects = tmp_path_factory.mktemp("mcp-projects")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryFile(mode="w+") as log:
        backend = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "reelio_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=BACKEND,
            env=os.environ | {"REELIO_PROJECTS_DIR": str(projects)},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = monotonic() + 8
            while True:
                try:
                    result = httpx.get(
                        f"{origin}/api/health", timeout=1, trust_env=False
                    )
                    assert result.json() == {"status": "ok"}
                    break
                except httpx.TransportError:
                    if backend.poll() is not None or monotonic() >= deadline:
                        log.seek(0)
                        pytest.fail(log.read())
                    sleep(0.05)
            yield origin
        finally:
            backend.terminate()
            try:
                backend.wait(timeout=5)
            except subprocess.TimeoutExpired:
                backend.kill()
                backend.wait(timeout=5)


@asynccontextmanager
async def connect(origin, *roots):
    options = ["-m", "reelio_mcp", "--api-url", origin]
    for root in roots:
        options.extend(["--media-root", str(root)])
    server = StdioServerParameters(command=sys.executable, args=options, cwd=BACKEND)
    async with (
        stdio_client(server) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        initialization = await asyncio.wait_for(session.initialize(), timeout=10)
        assert initialization.serverInfo.name == "Reelio"
        yield session


async def call(session, tool, **arguments):
    result = await asyncio.wait_for(session.call_tool(tool, arguments), timeout=15)
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


async def fails(session, tool, expected, **arguments):
    result = await asyncio.wait_for(session.call_tool(tool, arguments), timeout=15)
    assert result.isError
    assert expected.lower() in " ".join(item.text for item in result.content).lower()


@pytest.fixture
def synthetic_video(tmp_path, ffprobe):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is needed for the stdio video workflow")
    codecs = subprocess.check_output(
        [ffmpeg, "-hide_banner", "-encoders"], text=True, timeout=10
    )
    if "libx264 " not in codecs:
        pytest.skip("FFmpeg with libx264 is needed for the stdio video workflow")
    folder = tmp_path / "authorized"
    folder.mkdir()
    source = folder / "agent clip.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=cyan:s=64x48:r=30:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        timeout=10,
    )
    return source, ffmpeg, ffprobe


def test_stdio_discovery_projects_and_input_validation(local_api):
    async def exercise():
        async with connect(local_api) as session:
            discovered = (await session.list_tools()).tools
            assert {tool.name for tool in discovered} == TOOL_NAMES
            assert all(
                tool.description
                and tool.inputSchema
                and (tool.outputSchema or tool.name == "request_preview_frames")
                for tool in discovered
            )
            assert all(
                tool.inputSchema["additionalProperties"] is False for tool in discovered
            )
            await fails(session, "create_project", "validation", name="")
            await fails(
                session, "create_project", "unexpected", name="Invalid", path="/tmp"
            )
            await fails(session, "get_project", "uuid", project_id="../../projects")
            await fails(session, "list_projects", "100", limit=101)
            project = await call(session, "create_project", name="MCP discovery")
            identifier = project["id"]
            assert project["revision"] == 0 and project["asset_count"] == 0
            listed = await call(session, "list_projects", limit=1)
            assert listed["projects"] == [{"id": identifier, "name": "MCP discovery"}]
            loaded = await call(
                session, "get_project", project_id=identifier, include_assets=True
            )
            assert (
                loaded["assets"] == []
                and loaded["settings"]["resolution"]["width"] == 1920
            )
            effect = await call(
                session,
                "add_sound_effect",
                project_id=identifier,
                revision=0,
                sound="pop",
                start_us=500_000,
            )
            assert effect["revision"] == 1 and effect["clip_count"] == 1
            mix = await call(session, "get_audio_mix", project_id=identifier)
            track = await call(
                session,
                "get_audio_mix",
                project_id=identifier,
                track_id=mix["tracks"][0]["id"],
            )
            clip_id = track["clips"][0]["id"]
            faded = await call(
                session,
                "apply_audio_fade",
                project_id=identifier,
                revision=1,
                clip_id=clip_id,
                fade_out_us=40_000,
            )
            assert faded["revision"] == 2
            presets = await call(session, "list_camera_presets")
            assert len(presets["result"]) == 7
            aspect = await call(
                session,
                "set_output_aspect_ratio",
                project_id=identifier,
                revision=2,
                aspect="9:16",
            )
            assert aspect["revision"] == 3 and aspect["output_aspect_ratio"] == "9:16"
            camera = await call(session, "get_camera_effects", project_id=identifier)
            assert camera["effects"] == [] and camera["revision"] == 3
            bg = await call(
                session,
                "set_video_background",
                project_id=identifier,
                revision=3,
                preset="cinematic-blur",
            )
            assert bg["background"]["brightness"] == 0.52
            adjusted = await call(
                session,
                "set_video_background",
                project_id=identifier,
                revision=4,
                settings={"blur": 9},
            )
            assert adjusted["background"]["brightness"] == 0.52
            assert adjusted["background"]["blur"] == 9
            removed = await call(
                session,
                "set_video_background",
                project_id=identifier,
                revision=5,
                remove=True,
            )
            assert removed.get("background") is None and removed["revision"] == 6
            canvas = await call(
                session,
                "set_video_canvas",
                project_id=identifier,
                revision=6,
                change={"canvas": {"aspect": "3:2", "edge": 720}},
            )
            assert canvas["revision"] == 7 and canvas["canvas"]["aspect"] == "3:2"
            board = await call(
                session,
                "plan_battle",
                project_id=identifier,
                direction={"world": "peaks"},
            )
            assert board["scenes"][1]["action"] == "vault"
            saved = await call(
                session,
                "save_battle",
                project_id=identifier,
                request={"revision": 7, "board": board},
            )
            assert (
                saved["revision"] == 8
                and saved["timeline"]["battle"]["story"] == board["story"]
            )
            await fails(
                session,
                "import_media",
                "disabled",
                project_id=identifier,
                source_path="/tmp/media.mp4",
            )

    asyncio.run(exercise())


def test_stdio_rejects_unauthorized_paths_and_symlinks(local_api, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"external bytes")
    link = allowed / "link.mp4"
    try:
        link.symlink_to(outside)
    except OSError:
        link = None

    async def exercise():
        async with connect(local_api, allowed) as session:
            identifier = (await call(session, "create_project", name="Path checks"))[
                "id"
            ]
            for path, reason in [
                (outside, "outside the authorized"),
                (allowed / ".." / outside.name, "parent-directory"),
                (Path("relative.mp4"), "absolute"),
                (allowed, "outside the authorized"),
            ]:
                await fails(
                    session,
                    "import_media",
                    reason,
                    project_id=identifier,
                    source_path=str(path),
                )
            if link is not None:
                await fails(
                    session,
                    "import_media",
                    "symlinks",
                    project_id=identifier,
                    source_path=str(link),
                )
            project = await call(session, "get_project", project_id=identifier)
            assert project["asset_count"] == 0

    asyncio.run(exercise())
    assert outside.read_bytes() == b"external bytes"


def test_stdio_batch_is_atomic_and_api_writes_share_the_same_revision(
    local_api, synthetic_video
):
    source, _ffmpeg, _ffprobe = synthetic_video

    async def exercise():
        async with (
            connect(local_api, source.parent) as session,
            httpx.AsyncClient(base_url=local_api, trust_env=False) as api,
        ):
            project = await call(session, "create_project", name="Shared writers")
            identifier = project["id"]
            asset = await call(
                session, "import_media", project_id=identifier, source_path=str(source)
            )
            add = {
                "operation": "add",
                "asset_id": asset["id"],
                "source_end_us": 500_000,
            }
            await fails(
                session,
                "batch_edit",
                "validation",
                project_id=identifier,
                revision=0,
                edits=[],
            )
            await fails(
                session,
                "batch_edit",
                "Edit 2",
                project_id=identifier,
                revision=0,
                edits=[
                    add,
                    {**add, "timeline_start_us": 250_000},
                ],
            )
            untouched = await call(
                session, "get_timeline", project_id=identifier, include_clips=True
            )
            assert (
                untouched["revision"] == 0
                and untouched["clips"] == []
                and not untouched["can_undo"]
            )
            await fails(
                session,
                "add_clip",
                "integer",
                project_id=identifier,
                revision=0,
                asset_id=asset["id"],
                timeline_start_us=0.0,
            )
            clip_id, right_id = str(uuid4()), str(uuid4())
            committed = await call(
                session,
                "batch_edit",
                project_id=identifier,
                revision=0,
                edits=[
                    {**add, "clip_id": clip_id},
                    {
                        "operation": "split",
                        "clip_id": clip_id,
                        "timeline_time_us": 250_000,
                        "right_clip_id": right_id,
                    },
                ],
            )
            assert committed["revision"] == 1 and committed["created_clip_ids"] == [
                clip_id,
                right_id,
            ]
            undone = await call(session, "undo", project_id=identifier, revision=1)
            assert undone["clip_count"] == 0 and undone["can_redo"]
            redone = await call(session, "redo", project_id=identifier, revision=2)
            assert redone["clip_count"] == 2 and redone["revision"] == 3
            destination = f"/api/projects/{identifier}/timeline"
            mcp_result, http_result = await asyncio.gather(
                session.call_tool(
                    "move_clip",
                    {
                        "project_id": identifier,
                        "revision": 3,
                        "clip_id": clip_id,
                        "timeline_start_us": 750_000,
                    },
                ),
                api.post(f"{destination}/edits", json={"revision": 3, "edit": add}),
            )
            assert (not mcp_result.isError) != (http_result.status_code == 200)
            if mcp_result.isError:
                assert "timeline changed" in mcp_result.content[0].text.lower()
            else:
                assert http_result.status_code == 409
            updated = (await api.get(f"{destination}/state")).json()
            visible = await call(
                session,
                "get_timeline",
                project_id=identifier,
                include_clips=True,
                limit=1,
            )
            assert updated["revision"] == visible["revision"] == 4
            assert len(visible["clips"]) == 1 and visible["next_offset"] == 1
            recipes = await call(session, "list_editing_skills")
            assert "cinematic-intro" in recipes
            result = await call(
                session,
                "apply_editing_skill",
                project_id=identifier,
                skill="cinematic-intro",
                revision=4,
                title="Shared title",
            )
            assert result["revision"] == 5
            applied = (await api.get(f"{destination}/state")).json()
            assert (
                applied["timeline"]["motion"][0]["properties"]["text"] == "Shared title"
            )
            undone = await call(session, "undo", project_id=identifier, revision=5)
            assert undone["revision"] == 6 and undone["motion_count"] == 0

    asyncio.run(exercise())


def test_stdio_end_to_end_export_resumes_after_client_disconnect(
    local_api, synthetic_video, tmp_path
):
    source, ffmpeg, ffprobe = synthetic_video
    original = source.read_bytes()

    async def exercise():
        async with connect(local_api, source.parent) as session:
            project = await call(
                session,
                "create_project",
                name="Recoverable export",
                settings={
                    "resolution": {"width": 64, "height": 48},
                },
            )
            identifier = project["id"]
            asset = await call(
                session, "import_media", project_id=identifier, source_path=str(source)
            )
            metadata = await call(
                session,
                "get_media_metadata",
                project_id=identifier,
                asset_id=asset["id"],
            )
            assert metadata["has_audio"] and metadata["duration_us"] >= 1_500_000
            initial = await call(
                session,
                "add_clip",
                project_id=identifier,
                revision=0,
                asset_id=asset["id"],
            )
            clip_id = initial["created_clip_ids"][0]
            trimmed = await call(
                session,
                "trim_clip",
                project_id=identifier,
                revision=1,
                clip_id=clip_id,
                source_start_us=150_000,
                source_end_us=750_000,
            )
            assert trimmed["revision"] == 2
            camera = await call(
                session,
                "apply_camera_movement",
                project_id=identifier,
                revision=2,
                action={
                    "operation": "movement",
                    "clip_id": clip_id,
                    "primitive": "punch-in",
                },
            )
            assert camera["revision"] == 3
            first_page = await call(
                session,
                "get_camera_effects",
                project_id=identifier,
                clip_id=clip_id,
                limit=1,
            )
            assert first_page["effects"][0]["start_us"] == 150_000
            assert len(first_page["keyframes"]) == 1 and first_page["next_offset"] == 1
            presets = await call(session, "list_color_presets")
            assert {item["id"] for item in presets["result"]} == set(COLOR_PRESETS)
            grade = await call(
                session,
                "apply_color_grade",
                project_id=identifier,
                revision=3,
                clip_id=clip_id,
                preset="cinematic",
                intensity=0.6,
            )
            assert grade["revision"] == 4 and grade["grade_count"] == 1
            export = await call(
                session, "export_video", project_id=identifier, revision=4
            )
            assert export["status"] == "queued" and export["revision"] == 4

        async with (
            connect(local_api) as resumed,
            httpx.AsyncClient(base_url=local_api, trust_env=False) as api,
        ):
            reopened = await call(
                resumed, "get_project", project_id=identifier, include_assets=True
            )
            assert (
                reopened["revision"] == 4 and reopened["assets"][0]["id"] == asset["id"]
            )
            deadline = monotonic() + 8
            while True:
                job = await call(resumed, "get_export_status", project_id=identifier)
                assert job["id"] == export["id"]
                if job["status"] == "succeeded":
                    break
                assert job["status"] != "failed", job["error"]
                assert monotonic() < deadline
                await asyncio.sleep(0.05)
            assert job["video_url"].startswith(local_api)
            video = await api.get(job["video_url"], headers={"Range": "bytes=0-19"})
            assert video.status_code == 206 and b"ftyp" in video.content
            output = await api.get(job["video_url"])
            assert output.status_code == 200
            (tmp_path / "export.mp4").write_bytes(output.content)

    asyncio.run(exercise())
    assert source.read_bytes() == original
    export_path = tmp_path / "export.mp4"
    details = subprocess.check_output(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name:format=duration",
            str(export_path),
        ],
        text=True,
        timeout=10,
    )
    assert "codec_name=h264" in details and "codec_name=aac" in details
    assert "duration=0.600000" in details
    subprocess.run(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(export_path), "-f", "null", "-"],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:8000",
        "http://localhost:8000",
        "http://10.0.0.1",
        "http://user@127.0.0.1",
        "http://127.0.0.1/path",
        "http://127.0.0.1:0",
    ],
)
def test_mcp_requires_an_explicit_loopback_origin(url):
    with pytest.raises(ValueError, match="loopback"):
        loopback_origin(url)


def test_stdio_typography_mutations_use_shared_history(local_api):
    async def exercise():
        async with connect(local_api) as session:
            project = await call(session, "create_project", name="Agent typography")
            project_id = project["id"]
            await fails(
                session,
                "transcribe_media",
                "not found",
                project_id=project_id,
                asset_id=str(uuid4()),
            )
            await fails(
                session,
                "get_transcript",
                "not found",
                project_id=project_id,
                transcript_id=str(uuid4()),
            )
            added = await call(
                session,
                "add_text",
                project_id=project_id,
                revision=0,
                text="Bonjour",
                start_us=0,
                end_us=1_000_000,
                words=[{"text": "Bonjour", "start_us": 30_000, "end_us": 800_000}],
            )
            element_id = added["element_id"]
            styled = await call(
                session,
                "apply_caption_style",
                project_id=project_id,
                revision=1,
                element_id=element_id,
                preset="cinematic",
            )
            assert styled["revision"] == 2
            details = await call(
                session, "get_timeline", project_id=project_id, include_text=True
            )
            assert (
                details["text_count"] == 1
                and details["text"][0]["style"]["shadow"] == 2
            )
            assert details["text"][0]["words"] is None
            timed = await call(
                session,
                "get_timeline",
                project_id=project_id,
                include_text=True,
                include_words=True,
            )
            assert timed["text"][0]["words"][0]["text"] == "Bonjour"
            await fails(
                session,
                "edit_caption",
                "timeline changed",
                project_id=project_id,
                revision=1,
                element_id=element_id,
                text="Stale",
            )
            updated = await call(
                session,
                "edit_caption",
                project_id=project_id,
                revision=2,
                element_id=element_id,
                text="Bonjour à tous",
            )
            removed = await call(
                session,
                "delete_caption",
                project_id=project_id,
                revision=updated["revision"],
                element_id=element_id,
            )
            assert removed["text_count"] == 0
            undone = await call(
                session, "undo", project_id=project_id, revision=removed["revision"]
            )
            assert undone["text_count"] == 1

    asyncio.run(exercise())


def test_stdio_motion_preset_keyframes_and_shared_undo(local_api):
    async def exercise():
        async with connect(local_api) as session:
            catalog = await call(session, "list_motion_presets")
            assert {item["name"] for item in catalog["result"]} >= {
                "cinematic_title",
                "logo_reveal",
            }
            project = await call(session, "create_project", name="Agent motion")
            identifier = project["id"]
            title = await call(
                session,
                "apply_motion_preset",
                project_id=identifier,
                revision=0,
                preset="cinematic_title",
                text="Launch",
                start_us=0,
                end_us=1_000_000,
            )
            assert title["motion_count"] == 1
            element = title["element_id"]
            await fails(
                session,
                "set_keyframes",
                "changed",
                project_id=identifier,
                revision=0,
                element_id=element,
                keyframes=[],
            )
            result = await call(
                session,
                "set_keyframes",
                project_id=identifier,
                revision=1,
                element_id=element,
                keyframes=[
                    {
                        "property": "opacity",
                        "offset_us": 450_000,
                        "value": 0.75,
                        "easing": "ease_out",
                    }
                ],
            )
            assert result["revision"] == 2
            timeline = await call(
                session, "get_timeline", project_id=identifier, include_motion=True
            )
            assert timeline["motion"][0]["properties"]["text"] == "Launch"
            assert timeline["motion"][0]["keyframes"][0]["offset_us"] == 450_000
            await fails(
                session,
                "preview_motion",
                "primary track",
                project_id=identifier,
                revision=2,
            )
            undo = await call(session, "undo", project_id=identifier, revision=2)
            assert undo["motion_count"] == 1 and undo["revision"] == 3
            timeline = await call(
                session, "get_timeline", project_id=identifier, include_motion=True
            )
            assert timeline["motion"][0]["keyframes"] == []

    asyncio.run(exercise())


def test_stdio_scene_operations_use_authoritative_revision(local_api):
    async def exercise():
        async with connect(local_api) as session:
            project = await call(session, "create_project", name="Canvas from MCP")
            project_id = project["id"]
            catalog = await call(session, "list_scene_templates")
            assert len(catalog["templates"]) == 12
            result = await call(
                session,
                "apply_scene_template",
                project_id=project_id,
                revision=0,
                template="hero-introduction",
                options={"title": "MCP Canvas"},
            )
            assert result["revision"] == 1
            scene = await call(
                session,
                "get_scene",
                project_id=project_id,
                scene_id=result["scene_ids"][0],
            )
            assert scene["layers"][-1]["text"] == "MCP Canvas"
            await fails(
                session,
                "capture_website",
                "Approve",
                project_id=project_id,
                approval_id=str(uuid4()),
            )
            await call(session, "undo", project_id=project_id, revision=1)
            page = await call(session, "list_scenes", project_id=project_id, limit=5)
            assert page["scenes"] == []

    asyncio.run(exercise())


def test_stdio_clipping_reviews_candidates_and_creates_a_shared_short(
    local_api, tmp_path, ffprobe
):
    media = tmp_path / "demo.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=10:d=10",
            "-f",
            "lavfi",
            "-i",
            "sine=440:d=10",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(media),
        ],
        check=True,
        timeout=15,
    )

    async def exercise():
        async with connect(local_api, tmp_path) as session:
            project = await call(session, "create_project", name="MCP clipping source")
            project_id = project["id"]
            asset = await call(
                session, "import_media", project_id=project_id, source_path=str(media)
            )
            async with httpx.AsyncClient(trust_env=False) as client:
                source = await client.put(
                    f"{local_api}/api/projects/{project_id}/clipping/inputs/transcript",
                    json={
                        "asset_id": asset["id"],
                        "cues": [
                            {
                                "text": "Why use one variable?",
                                "start_us": 0,
                                "end_us": 4_000_000,
                            }
                        ],
                    },
                )
                assert source.status_code == 200, source.text
            looks = await call(
                session, "list_production_templates", project_id=project_id
            )
            assert any(t["id"] == "classic-blur" for t in looks["result"])
            video = await call(
                session,
                "automate_video",
                project_id=project_id,
                request={
                    "asset_id": asset["id"],
                    "plan": {"revision": 0, "template_id": "classic-blur"},
                },
            )
            draft = video["items"][0]["short"]
            child = draft["project_id"]
            edited = await call(
                session,
                "apply_project_template",
                project_id=child,
                request={
                    "revision": draft["revision"],
                    "look": {"template_id": "dynamic-fill"},
                },
            )
            assert edited["timeline"]["background"]["mode"] == "fill"
            batch = await call(
                session,
                "apply_short_templates",
                project_id=project_id,
                request={
                    "items": [{"project_id": child, "revision": edited["revision"]}],
                    "look": {"template_id": "standstill-source"},
                },
            )
            updated = batch["items"][0]
            assert updated["background"]["mode"] == "still"
            captioned = await call(
                session,
                "generate_short_captions",
                project_id=project_id,
                short_id=child,
                revision=updated["revision"],
            )
            assert captioned["captioned"]
            resolved = await call(
                session,
                "validate_edit_recipe",
                recipe={"schema_version": 1, "intensity": "cinematic"},
            )
            assert resolved["stabilize"] and resolved["grade"] == "cinematic"
            applied = await call(
                session,
                "apply_edit_recipe",
                project_id=child,
                revision=captioned["revision"],
                recipe={"intensity": "minimal", "background": "blur"},
            )
            assert applied["timeline"]["production"]["recipe"]["intensity"] == "minimal"
            assert applied["timeline"]["text"][0]["style"]["animation"] == "fade"
            learned = await call(
                session,
                "learn_edit_template",
                project_id=project_id,
                asset_id=asset["id"],
                category="Podcast",
            )
            saved = await call(
                session, "save_edit_template", request={"template": learned["template"]}
            )
            assert saved in (await call(session, "list_edit_templates"))["result"]
            exported = await call(
                session, "export_edit_template", template_id=saved["id"], version=1
            )
            assert exported == learned["template"]
            checked = await call(
                session,
                "validate_edit_template",
                project_id=project_id,
                asset_id=asset["id"],
                template=exported,
            )
            assert checked["compatible"]
            changed = await call(
                session,
                "apply_edit_template",
                project_id=child,
                request={
                    "revision": applied["revision"],
                    "id": saved["id"],
                    "version": 1,
                },
            )
            assert (
                changed["timeline"]["production"]["recipe"]["origin"]["id"]
                == saved["id"]
            )
            status = await call(
                session,
                "start_clipping_analysis",
                project_id=project_id,
                analysis={"asset_ids": [asset["id"]], "speech": "provided"},
            )
            params = {"project_id": project_id, "analysis_id": status["id"]}
            deadline = monotonic() + 15
            while status["status"] in {"running", "queued"} and monotonic() < deadline:
                await asyncio.sleep(0.1)
                status = await call(session, "get_analysis_status", **params)
            assert status["status"] == "succeeded", status
            found = await call(
                session,
                "search_transcript",
                **params,
                query="variable",
                start_us=100,
                end_us=9_000_000,
                limit=1,
            )
            assert found["items"][0]["cue"]["text"] == "Why use one variable?"
            generated = await call(
                session,
                "generate_clip_candidates",
                **params,
                options={"revision": 0, "duration_us": 5_000_000, "limit": 2},
            )
            pick = generated["items"][0]
            ranked = await call(
                session,
                "rank_clip_candidates",
                **params,
                recommendations={
                    "revision": generated["revision"],
                    "recommendations": [
                        {
                            "id": pick["id"],
                            "recommendation": {"title": "Change one thing", "rank": 1},
                        }
                    ],
                },
            )
            assert ranked["items"][0]["score"] == pick["score"]
            result = await call(
                session,
                "create_short_project",
                **params,
                candidate_id=pick["id"],
                plan={"revision": ranked["revision"], "output": {"width": 360}},
            )
            assert result["items"][0]["short"]["name"] == "Change one thing"

    asyncio.run(exercise())


def test_stdio_director_executes_and_shares_only_approved_frames(
    local_api, synthetic_video
):
    source, _, _ = synthetic_video

    async def exercise():
        async with connect(local_api, source.parent) as session:
            health = await call(session, "check_reelio_connection")
            assert health["status"] == "ok"
            project = await call(session, "create_project", name="MCP Director fixture")
            project_id = project["id"]
            asset = await call(
                session, "import_media", project_id=project_id, source_path=str(source)
            )
            created = await call(
                session,
                "create_director_session",
                project_id=project_id,
                brief={
                    "objective": "Trim a synthetic picture and measure it",
                    "sources": [asset["id"]],
                    "duration_us": 1_000_000,
                    "format": {"resolution": {"width": 320, "height": 180}},
                },
            )
            args = {"project_id": project_id, "session_id": created["id"]}
            saved = await call(
                session,
                "create_editing_plan",
                **args,
                request={
                    "revision": created["revision"],
                    "recipe": {
                        "workflow": "talking-head",
                        "preview": True,
                        "approvals": False,
                    },
                },
            )
            plan = saved["versions"][-1]["plan"]
            dry = await call(
                session, "dry_run_editing_plan", **args, request={"plan": plan}
            )
            assert dry["valid"]
            assert plan["stages"][0]["approval"]
            started = await call(
                session, "execute_editing_plan", **args, plan_id=plan["id"]
            )
            assert started["status"] == "approval"
            pending = await call(
                session, "resume_editing_plan", **args, plan_id=plan["id"]
            )
            assert pending["status"] == "approval"
            root = f"{local_api}/api/projects/{project_id}/director/sessions/{created['id']}"
            stage_id = plan["stages"][0]["id"]
            async with httpx.AsyncClient(trust_env=False) as client:
                route = f"{root}/stages/{stage_id}/grant"
                denied = await client.post(
                    route,
                    headers={
                        "X-Reelio-Director-Consent": "user-approved",
                        "X-Reelio-Client": "mcp",
                    },
                )
                assert denied.status_code == 422
                consent = await client.post(
                    route,
                    headers={
                        "Origin": local_api,
                        "Sec-Fetch-Site": "same-origin",
                        "X-Reelio-Director-Consent": "user-approved",
                    },
                )
                consent.raise_for_status()
            await call(
                session,
                "approve_plan_stage",
                **args,
                stage_id=stage_id,
                token=consent.json()["token"],
            )
            await call(session, "resume_editing_plan", **args, plan_id=plan["id"])
            deadline = monotonic() + 12
            while monotonic() < deadline:
                status = await call(session, "get_plan_status", **args)
                if status["status"] not in {"queued", "running"}:
                    break
                await asyncio.sleep(0.2)
            assert status["status"] == "succeeded", status
            render_id = status["renders"][0]["id"]
            report = await call(
                session, "get_quality_report", **args, render_id=render_id
            )
            assert report["frames"] == 30
            await fails(
                session,
                "request_preview_frames",
                "one-time",
                **args,
                render_id=render_id,
                indices=[0],
                token="fixture-token-with-no-user-approval",
            )
            route = f"{local_api}/api/projects/{project_id}/director/sessions/{created['id']}/renders/{render_id}/frames/grant"
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.post(
                    route,
                    json={"indices": [0]},
                    headers={
                        "Origin": local_api,
                        "Sec-Fetch-Site": "same-origin",
                        "X-Reelio-Director-Consent": "user-approved",
                    },
                )
                response.raise_for_status()
            token = response.json()["token"]
            approved = await session.call_tool(
                "request_preview_frames",
                args | {"render_id": render_id, "indices": [0], "token": token},
            )
            assert (
                not approved.isError
                and len(approved.content) == 1
                and approved.content[0].type == "image"
            )
            await fails(
                session,
                "request_preview_frames",
                "one-time",
                **args,
                render_id=render_id,
                indices=[0],
                token=token,
            )

    asyncio.run(exercise())


def test_stdio_workflow_submission_progress_and_control(local_api, synthetic_video):
    async def exercise():
        source, _, _ = synthetic_video
        async with connect(local_api, source.parent) as session:
            project = await call(session, "create_project", name="Workflow bridge")
            scope = {"project_id": project["id"]}
            asset = await call(
                session, "import_media", **scope, source_path=str(source)
            )
            spec = {
                "name": "Bridge",
                "request_id": str(uuid4()),
                "revision": 0,
                "tasks": [
                    {
                        "id": "video",
                        "action": {"kind": "import", "asset_id": asset["id"]},
                    },
                    {
                        "id": "measure",
                        "needs": ["video"],
                        "approval": True,
                        "action": {"kind": "analyze"},
                    },
                ],
            }
            run = await call(session, "start_workflow", **scope, workflow=spec)
            key = {**scope, "run_id": run["id"]}

            async def until(expected):
                deadline = monotonic() + 5
                while True:
                    state = await call(session, "get_workflow", **key)
                    if state["status"] == expected:
                        return state
                    assert monotonic() < deadline, state
                    await asyncio.sleep(0.05)

            state = await until("approval")
            assert state["tasks"]["video"]["artifact"]["asset_id"] == asset["id"]
            assert (await call(session, "list_workflows", **scope))["result"][0][
                "id"
            ] == run["id"]
            events = await call(session, "get_workflow_events", **key, after=1)
            assert events["result"][0]["cursor"] == 2
            await call(session, "control_workflow", **key, command="pause")
            await until("paused")
            await call(session, "control_workflow", **key, command="resume")
            assert not (await until("approval"))["tasks"]["measure"]["approved"]
            await call(session, "control_workflow", **key, command="cancel")
            await until("cancelled")
            production = await call(
                session,
                "start_production",
                **scope,
                request={
                    "request_id": str(uuid4()),
                    "revision": 0,
                    "production": {
                        "sources": [asset["id"]],
                        "autonomy": "plan",
                        "instruction": "Make a 1 second edit.",
                    },
                },
            )
            key = {**scope, "run_id": production["id"]}
            tasks = (await until("succeeded"))["tasks"]
            assert (
                "apply" not in tasks
                and tasks["quality"]["artifact"]["output"]["validation"]["valid"]
            )

            indexed = await call(
                session,
                "analyze_media",
                **scope,
                request={
                    "request_id": str(uuid4()),
                    "revision": 0,
                    "asset_id": asset["id"],
                    "action": {"kind": "media_index", "ocr": False},
                },
            )
            key = {**scope, "run_id": indexed["id"]}
            media = (await until("succeeded"))["tasks"]["analysis"]["artifact"]
            assert media["frames"] and media["highlights"]
            page = await call(
                session, "search_media", **scope, request={"query": "cyan"}
            )
            assert page["matches"][0]["asset_id"] == asset["id"]

    asyncio.run(exercise())


def test_stdio_canvas_variants_share_revision(local_api, synthetic_video, tmp_path):
    source, _, ffprobe = synthetic_video

    async def exercise():
        async with (
            connect(local_api, source.parent) as session,
            httpx.AsyncClient(base_url=local_api, trust_env=False) as api,
        ):
            project = (await call(session, "create_project", name="Variants"))["id"]
            asset = await call(
                session, "import_media", project_id=project, source_path=str(source)
            )
            edit = await call(
                session,
                "add_clip",
                project_id=project,
                revision=0,
                asset_id=asset["id"],
            )
            run = await call(
                session,
                "export_aspect_ratios",
                project_id=project,
                revision=edit["revision"],
                request_id=str(uuid4()),
                canvases=[
                    {
                        "aspect": "custom",
                        "width": 144,
                        "height": 144,
                        "framing": {"mode": "smart"},
                    },
                    {
                        "aspect": "custom",
                        "width": 144,
                        "height": 96,
                        "framing": {"mode": "fit"},
                    },
                ],
            )
            base = f"/api/projects/{project}/workflows/{run['id']}/tasks"
            approved = set()
            deadline = monotonic() + 40
            while run["status"] != "succeeded":
                assert (
                    run["status"] not in ("failed", "cancelled")
                    and monotonic() < deadline
                ), run
                for key, task in run["tasks"].items():
                    if task["status"] == "approval" and key not in approved:
                        assert key in ("export1", "export2")
                        (
                            await api.post(
                                f"{base}/{key}/approve",
                                headers={
                                    "origin": local_api,
                                    "sec-fetch-site": "same-origin",
                                },
                            )
                        ).raise_for_status()
                        approved.add(key)
                await asyncio.sleep(0.15)
                run = await call(
                    session, "get_workflow", project_id=project, run_id=run["id"]
                )
            assert approved == {"export1", "export2"}
            for i, height in enumerate((144, 96), 1):
                path = tmp_path / f"version-{i}.mp4"
                path.write_bytes(
                    (await api.get(f"{base}/export{i}/video"))
                    .raise_for_status()
                    .content
                )
                assert (
                    subprocess.check_output(
                        [
                            ffprobe,
                            "-v",
                            "error",
                            "-select_streams",
                            "v:0",
                            "-show_entries",
                            "stream=width,height",
                            "-of",
                            "csv=p=0",
                            path,
                        ],
                        text=True,
                    ).strip()
                    == f"144,{height}"
                )
            current = await call(session, "get_camera_effects", project_id=project)
            assert current["revision"] == edit["revision"] and not current.get("canvas")

    asyncio.run(exercise())
