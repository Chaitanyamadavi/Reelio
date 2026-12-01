# Reelio architecture

Reelio is a hybrid-first, local-first video production platform for
natural-language editing, stream clipping, screenshot-to-video,
website-to-video, and cinematic product launch videos. External agents such
as Claude Code and Codex will make creative decisions and submit editing
requests. Reelio will process media, render previews and exports, and
store project data on the user's device. Any future agent integration
must make clear what project context leaves the device.

## Phase 0

The React frontend calls `GET /api/health` on its own origin. Vite
forwards the request to FastAPI on loopback, where a Pydantic model
defines the `{"status":"ok"}` response. The status indicates that the API
is responding. There is no project or media state to check in Phase 0.

| Boundary | Role and technology |
| --- | --- |
| Frontend (`frontend/`) | React, Vite, TypeScript, Tailwind CSS, and shadcn/ui for the UI. ESLint and Vitest for code checks and tests. |
| Backend API (`backend/`) | Python, FastAPI, Pydantic, and Uvicorn for local HTTP and request/response contracts. Ruff and Pytest for code checks and tests. |
| Renderer (`renderer/`) | Reserved directory for the future local renderer. |
| Tooling | npm workspaces and uv for dependency management. |

## Planned component boundaries

- **Core editing engine** will validate and apply edits to the timeline.
  It should stay independent of FastAPI, the MCP transport, and the
  frontend. The API and MCP server will call the same core operations.
- **MCP server** will adapt the official Python MCP SDK and its FastMCP
  interface to the core. External agents will use structured tools to
  inspect projects and propose or apply edits.
- **Backend API** will expose local project operations, media metadata,
  previews, and rendering jobs to the frontend. SQLite is planned for
  durable local project data and job state. Media files and exports
  will live on the local filesystem.
- **Frontend** will present project state and send edit requests through
  the API. It will depend on the API contract and can be developed and
  tested independently of the core and MCP server.
- **Media processing and capture** will use FFprobe for metadata,
  FFmpeg for transcoding and clipping, OpenCV for frame analysis,
  PySceneDetect for scene boundaries, and faster-whisper for local
  transcription. Playwright and Chromium will support website capture
  when the website-to-video workflow is implemented.

## Shared non-destructive timeline

The planned timeline will reference source assets and store edit
decisions separately. Preview and export workers will consume a timeline
snapshot while source media remains intact. All seven editing modules
will write to this shared timeline through the core.

| Module | Planned responsibility |
| --- | --- |
| Cut | Trim, split, and arrange clips. |
| Typography | Place and style titles, captions, and text overlays. |
| Motion | Define animations, keyframes, and transitions. |
| Audio | Arrange and mix sound, music, and narration. |
| Camera | Reframe, pan, and zoom within shots. |
| Visual | Apply looks, filters, effects, and other visual adjustments. |
| Scene | Group and sequence shots and layers into scenes. |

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
desktop packaging. Phase 0 uses local development services and requires
no paid APIs, cloud services, local LLMs, or video and ML packages.
