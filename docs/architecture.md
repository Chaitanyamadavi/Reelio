# Reelio architecture

Reelio is a hybrid-first, local-first video production platform for
natural-language editing, stream clipping, screenshot-to-video,
website-to-video, and cinematic product launch videos. External agents such
as Claude Code and Codex will make creative decisions and submit editing
requests. Reelio will process media, render previews and exports, and
store project data on the user's device. The MCP server returns project
metadata and edit results to the agent client.
The agent client's configuration determines where it sends that context.

## Implemented boundaries

The React frontend calls `GET /api/health` on its own origin. Vite
forwards the request to FastAPI on loopback, where a Pydantic model
defines the `{"status":"ok"}` response. This check reports API liveness.
The same proxy forwards project and media requests.

| Boundary | Role and technology |
| --- | --- |
| Frontend (`frontend/`) | React, Vite, TypeScript, Tailwind CSS, and shadcn/ui for the UI. ESLint and Vitest for code checks and tests. |
| Backend API (`backend/reelio_api/`) | FastAPI and Uvicorn for local HTTP, project routes, and mapping core errors to HTTP responses. |
| Core (`backend/reelio_core/`) | Versioned Pydantic models, Cut operations, bounded history, local persistence, and FFprobe metadata extraction. The core is independent of FastAPI and rendering. |
| Renderer (`backend/reelio_render/`) | FFmpeg render planning, MP4 output, and background job status. |
| MCP (`backend/reelio_mcp/`) | FastMCP over stdio, typed tools, and a client for the loopback API. |
| Tooling | npm workspaces and uv for dependency management. ESLint, Vitest, Ruff, and Pytest for checks. |

## Planned component boundaries

- **Core editing engine** validates and applies Cut edits to the timeline.
  It should stay independent of FastAPI, the MCP transport, and the
  frontend. The API calls the core for browser and agent requests.
- **MCP server** uses FastMCP from the official SDK's maintained 1.x
  line. Claude Code and Codex can launch it over stdio. The server
  adapts typed tools to the same API used by the browser.
- **Backend API** exposes local projects and media metadata and will
  eventually handle previews and rendering jobs. Phase 1 uses project
  JSON for durable state. SQLite remains an option for future job
  state or project indexing. Media and exports live on the local filesystem.
- **Frontend** will present project state and send edit requests through
  the API. It refreshes the project list, open media library, and
  timeline about every two seconds so agent edits appear without a restart.
- **Media processing and capture** uses FFprobe for metadata. Later phases
  will use OpenCV for frame analysis,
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
Tracks hold independent sequences of clips. Cut permits gaps and
adjacent clips but rejects overlap on the same track. Compositing
between tracks belongs to a later phase.

New projects have an empty timeline. Importing media adds an asset
record and updates the project's modification time. Cut updates the
shared timeline separately. Future editing
modules will write to the shared timeline through the core, and preview
and export workers will consume snapshots.

| Module | Planned responsibility |
| --- | --- |
| Cut | Implemented. Add, trim, split, move, delete, and ripple delete. |
| Typography | Place and style titles, captions, and text overlays. |
| Motion | Define animations, keyframes, and transitions. |
| Audio | Arrange and mix sound, music, and narration. |
| Camera | Reframe, pan, and zoom within shots. |
| Visual | Apply looks, filters, effects, and other visual adjustments. |
| Scene | Group and sequence shots and layers into scenes. |

## Cut operations and history

Cut takes a project snapshot and a typed command and returns a validated
timeline. Add appends unless a destination time is supplied. Trim anchors
the clip's timeline start and replaces its source endpoints within the
asset bounds. Split keeps the left clip's ID, creates a right clip with
a new ID, and preserves the full covered timeline range. For still-image
holds, each part starts at source time zero. Move preserves the source
range. Ordinary delete leaves a gap. Ripple delete shifts clips at or
after the removed interval left by its exact duration on the same track,
retaining any pre-existing gaps.

The store saves the timeline and its undo and redo stacks in one atomic
manifest replacement. Phase 1 documents start at revision zero with
empty history. Every effective edit, undo, or redo advances the revision.
Failed and no-op edits leave history intact. An effective edit clears redo.
The 50-step stacks store timeline snapshots only. Media imports retain
history and are unaffected by undo. One process lock serializes
read-modify-write operations and stale revisions are rejected. A batch
applies 1–50 commands in order to an in-memory snapshot while holding the
same mutation lock. If every command succeeds, the store writes once and
records one undo step. A validation failure preserves both timeline and
history. Optional clip UUIDs let later commands refer to clips created
earlier in the same batch.

## MCP and shared authority

The MCP server forwards reads and writes to a numeric loopback FastAPI
origin. FastAPI is the sole mutation and rendering service. It owns the
project root, serialization lock, revision checks, and export queue.
MCP stdio processes can disconnect independently of that service. Projects,
assets, valid timeline revisions, and history remain on disk. Active and
recent exports can be queried after reconnecting while the API stays up.

Tools use project or asset UUIDs to address data. The MCP process accepts
a local source path only for media import. The startup allowlist defines
which directories may supply files. The adapter rejects traversal,
symlinks, and nonregular files, then streams the authorized file to the
API's existing import pipeline. Originals stay read-only. API calls have
bounded deadlines, and the renderer's existing job timeout still applies.

Default tool responses contain project IDs, counts, revisions, history
flags, or export job state. Optional paged detail returns media and clip
references. Export returns a local playback URL, and MCP responses carry
no media payloads.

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
the source of truth. Run one authoritative API process per storage root
and keep that root writable by its local user.

## Rendering and distribution

At submission, the renderer validates an immutable timeline revision
and prepares an ordered render plan for the first track. It rejects
clips on any additional track, unsupported media types,
overlap, unsupported output settings, and clips shorter than an output
frame after rounding. Original files stay in project media storage and
are opened read-only. FFmpeg receives an already open source descriptor
with an input protocol and format allowlist.

A background worker executes the plan. It rounds absolute timeline boundaries onto the output
frame grid, seeks to each source start, and re-encodes segments to uniform
H.264. It letterboxes to the requested resolution and fills timeline
gaps with black frames. Audio is resampled to 48 kHz stereo, with silence
for gaps, missing audio, or the remainder of a short source audio stream.
The final mux copies normalized video and encodes AAC once. Output becomes
visible only after a successful render and is served with byte-range playback.
The worker keeps one active job and up to 64 recent in-memory statuses.
A backend restart clears job status. Completed output files remain on disk.

Remotion remains a candidate for React-based compositions. Keep its integration behind the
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
desktop packaging. Phase 3 uses local services, stdio MCP, and system
FFprobe and FFmpeg. The remaining editing engines are planned for later phases.
