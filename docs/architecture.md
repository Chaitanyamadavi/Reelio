# Reelio architecture

Reelio is a hybrid-first, local-first video production platform for
natural-language editing, stream clipping, screenshot-to-video,
website-to-video, and cinematic product launch videos. External agents such
as Claude Code and Codex will make creative decisions and submit editing
requests. Reelio will process media, render previews and exports, and
store project data on the user's device. Any future agent integration
must make clear what project context leaves the device.

## Implemented boundaries

The React frontend calls `GET /api/health` on its own origin. Vite
forwards the request to FastAPI on loopback, where a Pydantic model
defines the `{"status":"ok"}` response. This check reports API liveness.
The same proxy forwards project and media requests.

| Boundary | Role and technology |
| --- | --- |
| Frontend (`frontend/`) | React, Vite, TypeScript, Tailwind CSS, and shadcn/ui for the UI. ESLint and Vitest for code checks and tests. |
| Backend API (`backend/reelio_api/`) | FastAPI and Uvicorn for local HTTP, project routes, and mapping core errors to HTTP responses. |
| Core (`backend/reelio_core/`) | Versioned Pydantic models, local project persistence, and FFprobe metadata extraction. The core is independent of FastAPI. |
| Renderer (`renderer/`) | Reserved directory for the future local renderer. |
| Tooling | npm workspaces and uv for dependency management. ESLint, Vitest, Ruff, and Pytest for checks. |

## Planned component boundaries

- **Core editing engine** will validate and apply edits to the timeline.
  It should stay independent of FastAPI, the MCP transport, and the
  frontend. The API and MCP server will call the same core operations.
- **MCP server** will adapt the official Python MCP SDK and its FastMCP
  interface to the core. External agents will use structured tools to
  inspect projects and propose or apply edits.
- **Backend API** exposes local projects and media metadata and will
  eventually handle previews and rendering jobs. Phase 1 uses project
  JSON for durable state. SQLite remains an option for future job
  state or project indexing. Media and exports live on the local filesystem.
- **Frontend** will present project state and send edit requests through
  the API. It will depend on the API contract and can be developed and
  tested independently of the core and MCP server.
- **Media processing and capture** uses FFprobe for metadata. Later phases
  will use FFmpeg for transcoding and clipping, OpenCV for frame analysis,
  PySceneDetect for scene boundaries, and faster-whisper for local
  transcription. Playwright and Chromium will support website capture
  when the website-to-video workflow is implemented.

## Shared non-destructive timeline

A project document contains settings, media asset records, and one
timeline. Project, media asset, settings, timeline, track, and clip each
have a `schema_version` of `1`. The models reject unsupported versions,
duplicate IDs within their scope, and clip references to missing assets.
Project creation and modification times are recorded in UTC. Output
resolution and rational frame rate are project settings.

Clips reference the UUID of a source asset and use integer microseconds.
Each clip has an inclusive source start, an exclusive source end, and a
timeline start. Its timeline duration is the difference between the
source timestamps. The models cap timestamps at JavaScript's maximum
safe integer and check source ranges against known asset duration.
A still image has no inherent duration, so an image clip starts at
source time zero and uses its source end as its hold duration.
Tracks hold independent sequences of clips. Overlap and compositing
rules belong to future editing modules.

New projects have an empty timeline. Importing media adds an asset
record and updates the project's modification time. Future editing
modules will write to the shared timeline through the core, and preview
and export workers will consume snapshots.

| Module | Planned responsibility |
| --- | --- |
| Cut | Trim, split, and arrange clips. |
| Typography | Place and style titles, captions, and text overlays. |
| Motion | Define animations, keyframes, and transitions. |
| Audio | Arrange and mix sound, music, and narration. |
| Camera | Reframe, pan, and zoom within shots. |
| Visual | Apply looks, filters, effects, and other visual adjustments. |
| Scene | Group and sequence shots and layers into scenes. |

## Project storage and importing

The storage root defaults to `data/projects`. A UUID identifies each
project directory. Its `project.json` is validated on load. Updates write
to a temporary sibling file and atomically replace the manifest. The
single local backend process serializes manifest updates so concurrent
imports preserve each other's changes.

The browser streams only the selected file's bytes. The server derives
storage paths from project and asset UUIDs, rejects symlinked project
paths, and uses the submitted filename for display metadata. A staged
file is probed before it becomes a project asset. FFprobe receives the
staged file as a seekable descriptor and runs with an allowlist of
demuxers and the `fd` protocol, which prevents opening media paths or URLs
from inside imported files. Metadata extraction has a timeout and
reports missing FFprobe separately from invalid media.
[FFprobe documentation](https://ffmpeg.org/ffprobe.html) ·
[FFmpeg fd protocol](https://ffmpeg.org/ffmpeg-protocols.html#fd).

An import that fails to update the manifest removes the new copy. The
media copy and manifest are separate files, so an abrupt process or
machine shutdown can leave an unreferenced file. The manifest remains
the source of truth. The storage root is intended for one backend
process and should be writable only by its local user.

## Rendering and distribution

The renderer will turn timeline snapshots into previews and exports.
FFmpeg is planned for media processing and encoding. Remotion is a
candidate for React-based compositions. Keep its integration behind the
renderer boundary so the timeline format can remain independent of the
composition implementation.

Before adopting or distributing Remotion, review the applicable version
of its license against Reelio's team size, commercial distribution
model, and automated rendering use case. Company licensing may apply.
Also review the license of any bundled FFmpeg build and codecs before
desktop distribution. [Remotion license FAQ](https://www.remotion.dev/docs/license/faq) ·
[Remotion terms](https://www.remotion.dev/docs/terms) ·
[FFmpeg legal information](https://ffmpeg.org/legal.html).

Linux is the initial development target. Tauri is planned for future
desktop packaging. Phase 1 uses local services and the system FFprobe
executable. Rendering and agent integrations are planned for later phases.
