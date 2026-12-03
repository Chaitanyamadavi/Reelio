# Reelio

Reelio is a local-first video production platform. Create and reopen local projects, import media, edit the shared timeline,
and export a playable MP4 from the React app or a local MCP client.

## Prerequisites

- Node.js 22.13+ or 24+ with npm
- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH
- [FFprobe](https://ffmpeg.org/download.html) 6.1+ with the `fd` protocol for media imports.
  Most FFmpeg packages include it. Verify the installation with `ffprobe -protocols`.
- FFmpeg 6.1+ with the `fd` protocol, `libx264`, and AAC encoding for export.

Install the JavaScript and Python dependencies from the repository root.

```sh
npm ci
uv sync --project backend --locked
```

The repository includes `package-lock.json` and `backend/uv.lock` for
reproducible installs. uv creates and manages `backend/.venv`.

## Local development

```sh
npm run dev
```

Open [Reelio](http://127.0.0.1:5173). The app checks
`GET /api/health` through the Vite proxy and shows whether it can reach
FastAPI. The backend is available directly at
[http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health) and
serves its [OpenAPI schema](http://127.0.0.1:8000/openapi.json).

Both services bind to `127.0.0.1` and reload as you edit. Use
`Ctrl+C` to stop them. To run them independently, use `npm run dev:api`
and `npm run dev:web` in separate terminals.

Defaults work without a `.env` file. To configure the combined
launcher, copy [`.env.example`](.env.example) to `.env` at the repository
root and set the values you need. If you start the services separately,
set the corresponding environment variables in both shells as needed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `UVICORN_PORT` | `8000` | FastAPI port and the Vite proxy's destination port |
| `REELIO_WEB_PORT` | `5173` | Vite development server port |
| `REELIO_PROJECTS_DIR` | `data/projects` | Root for all project data. Relative paths are relative to the repository root. |
| `REELIO_FFMPEG` | `ffmpeg` | FFmpeg executable name on PATH or absolute path to the executable |
| `REELIO_FFPROBE` | `ffprobe` | FFprobe executable name on PATH or absolute path to the executable |

Vite supplies the same-origin API proxy in development and local preview.
A standalone static host for the built frontend would need to route
`/api` to the backend.

## Projects and media

Enter a name and select **Create project**, or use **Open project** to
load an existing one. Choose a file with **Media file** and select
**Import media**. The project view shows the type, duration, dimensions,
frame rate, codecs, and audio availability reported by FFprobe. Fields
that do not apply or that FFprobe cannot determine are displayed as a dash.

Reelio copies each file into the project's media directory and keeps your
original file intact. Project data lives in `data/projects/<project-id>/`
by default. Keep the `project.json` manifest and the `media/` directory
together when backing up a project.

Imports are limited to 1 GiB per file. Reelio accepts supported MP4/MOV,
Matroska/WebM, WAV, MP3, FLAC, Ogg, and still JPEG, PNG, WebP, BMP, or TIFF
inputs. Codec coverage depends on the FFprobe build. If FFprobe is
unavailable, the health check and project creation and loading still work.

## Editing and export

Use **Add to timeline** to append a library asset. Select a clip on the
timeline to trim, split, move, or delete it. The UI accepts seconds with
up to six decimal places. Trim changes the source range while keeping
the timeline start fixed. Split uses an absolute timeline time within
the clip. **Delete** leaves a gap. **Ripple delete** shifts later clips
on that track left by the deleted clip's duration. Other tracks and
existing gaps are preserved. Clips on the same track can touch at
their boundaries. Overlapping clips on the same track are rejected.

**Undo** and **Redo** keep up to 50 timeline edits across restarts.
Importing an asset leaves edit history intact. Each edit uses a revision
number. If another client has changed the timeline, reload it before
retrying.

Use **Export MP4** to render the current revision. Reelio shows the
job status and plays the output when ready. Export supports video clips
with known duration on the first track. Other tracks must be empty.
The exporter fills gaps with black video and silence, preserves the first
audio stream when present, and produces H.264 video with stereo AAC.
Clip and gap boundaries round to the nearest output frame.

Exports are stored in `data/projects/<project-id>/exports/<job-id>.mp4`.
Reelio runs one export at a time. The server keeps recent job statuses
in memory, while the MP4 files persist on disk. Exports support even
dimensions within 4K UHD pixel limits, 1–120 fps, up to 200 clips,
and up to two hours of timeline duration. A clip must occupy at
least one output frame.

## Project API

| Method | Endpoint | Behavior |
| --- | --- | --- |
| POST | `/api/projects` | Create a project from JSON with a `name` and optional `settings`. Defaults are 1920 × 1080 at 30 fps. |
| GET | `/api/projects` | List project summaries, most recently modified first. |
| GET | `/api/projects/{project_id}` | Load a project's settings, assets, and timeline. |
| POST | `/api/projects/{project_id}/assets?filename=clip.mp4` | Import raw file bytes sent with `Content-Type: application/octet-stream`. Returns the new asset's metadata. |
| GET | `/api/projects/{project_id}/snapshot` | Read a project and its timeline revision from one snapshot. |
| GET | `/api/projects/{project_id}/assets/{asset_id}` | Read one asset's metadata. |
| GET | `/api/projects/{project_id}/timeline` | Read the timeline. New projects start with zero tracks. |
| GET | `/api/projects/{project_id}/timeline/state` | Read the timeline, revision, and undo/redo availability. |
| POST | `/api/projects/{project_id}/timeline/edits` | Apply an edit with `revision` and an `edit` object. |
| POST | `/api/projects/{project_id}/timeline/batch` | Apply 1–50 ordered edits as one atomic revision. Send `revision` and an `edits` array. |
| POST | `/api/projects/{project_id}/timeline/undo` | Undo using the current `revision`. |
| POST | `/api/projects/{project_id}/timeline/redo` | Redo using the current `revision`. |
| POST | `/api/projects/{project_id}/exports` | Start a background MP4 export using the current `revision`. Returns `202` and a job ID. |
| GET | `/api/projects/{project_id}/exports` | Read the latest retained job for this project. |
| GET | `/api/projects/{project_id}/exports/{job_id}` | Get the job status and any export error. |
| GET | `/api/projects/{project_id}/exports/{job_id}/video` | Play or retrieve the completed MP4. Supports byte ranges. |

An add request looks like this, with the imported asset's actual UUID.
The `edit.operation` values are `add`, `trim`, `split`, `move`,
`delete`, and `ripple_delete`.

```json
{
  "revision": 0,
  "edit": {
    "operation": "add",
    "asset_id": "00000000-0000-4000-8000-000000000001",
    "source_start_us": 100000,
    "source_end_us": 1600000
  }
}
```

Add defaults to appending on the first track. Supply `track_id` to target
an existing track, `new_track_name` to create one, or `timeline_start_us`
to set a position. Split takes `timeline_time_us`. Move accepts
`timeline_start_us` and an optional destination `track_id`.

Project identifiers are UUIDs. The API returns `404` for an unknown project,
`422` for invalid input or media, `413` for excess upload size, and `503`
when FFprobe is unavailable. Stale revisions, unavailable undo or redo,
and an active export return `409`. A render-time failure appears in the
job status.

## Checks

Run these from the repository root.

```sh
npm run lint
npm test
npm run build
```

The frontend uses ESLint and Vitest. The backend uses Ruff for linting and
format checks, and Pytest for the core and API. The frontend build also runs
the TypeScript compiler. Install FFprobe and FFmpeg with `libx264`
and AAC to run the full media and export integration tests. The MCP tests
launch the official SDK's stdio client and a temporary loopback API.

## Repository layout

```text
frontend/   React app, shadcn/ui components, and frontend tooling
backend/    FastAPI, Reelio Core, FFmpeg renderer, stdio MCP server, and Python tests
renderer/   Renderer boundary documentation
docs/       Architecture and technology plan
scripts/    Combined local development launcher
```

See the [architecture plan](docs/architecture.md) for the planned editing
engine, agent integration, and rendering approach.

## Connect an external agent with MCP

Reelio uses FastMCP from the official Python MCP SDK's maintained 1.x
line. After `uv sync --project backend --locked`, start the authoritative
API with `npm run dev` or `npm run dev:api`. Keep one API process per
project storage root. The agent starts a separate stdio server that
uses the same loopback API as the browser.

In the examples, replace `/absolute/path/to/Reelio` with your checkout
and `/absolute/path/to/media-inbox` with an existing directory containing
files you want to expose to the agent. Repeat `--media-root` to authorize
additional directories, or omit it to disable agent media imports.
The agent uses absolute paths under the allowed roots. For a different
backend port, update `--api-url` to the matching numeric loopback origin.

### Claude Code

Run this from the workspace where Reelio should be available.

```sh
claude mcp add --scope local --transport stdio reelio -- \
  uv run --directory /absolute/path/to/Reelio/backend --locked \
  python -m reelio_mcp --api-url http://127.0.0.1:8000 \
  --media-root /absolute/path/to/media-inbox
```

Use `claude mcp list` to check registration and `/mcp` inside Claude Code
to check the connection. [Claude Code MCP setup](https://code.claude.com/docs/en/mcp).

### Codex

Add the following to `~/.codex/config.toml`. If the client cannot find
`uv` on PATH, use its absolute executable path as the command.

```toml
[mcp_servers.reelio]
command = "uv"
args = [
  "run", "--directory", "/absolute/path/to/Reelio/backend", "--locked",
  "python", "-m", "reelio_mcp",
  "--api-url", "http://127.0.0.1:8000",
  "--media-root", "/absolute/path/to/media-inbox",
]
tool_timeout_sec = 75
```

Use `codex mcp list` to check registration and `/mcp` in the Codex CLI
to check the connection. [Codex MCP setup](https://developers.openai.com/codex/mcp).

### MCP tool reference

| Capability | Tools and behavior |
| --- | --- |
| Projects and media | `list_projects`, `create_project`, `get_project`, `import_media`, `get_media_metadata`, `get_timeline` |
| Cut and history | `add_clip`, `trim_clip`, `split_clip`, `move_clip`, `delete_clip`, `ripple_delete`, `undo`, `redo` |
| Atomic editing | `batch_edit` applies 1–50 ordered Cut commands in one revision and one undo step. |
| Export | `export_video` starts a job. `get_export_status` returns its state and, on success, a local video URL. Omit the job ID to find the most recent retained export for that project. |

Read the current revision before editing. Lists and details use
`offset`, `limit`, and `next_offset`. Request `include_assets` for media IDs
and project settings, or `include_clips` for clip IDs and timings. Add and
split return the IDs they create. In a batch, set an add's `clip_id` or
a split's `right_clip_id` to a fresh UUID when a later command needs to refer
to it. A failed command aborts the whole batch and identifies the command
that failed. All cut times are integer microseconds.

If an agent disconnects, reconnect and use the project ID with
`get_timeline` or `get_project` before retrying an edit. A stale revision
is rejected. Open browser projects refresh automatically. Timeline
history survives backend restarts. Export statuses remain available
only while the backend retains the jobs, and completed videos remain
on disk.

The MCP server has access to the projects under the API's configured
storage root. Set `REELIO_PROJECTS_DIR` on the backend to choose that
scope. The MCP tools send metadata and editing results to the agent
client. They keep media bytes local, with the client responsible for
how it uses the metadata.
