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
| Core (`backend/reelio_core/`) | Versioned Pydantic models, Cut, Typography, and Motion operations, bounded history, local persistence, and FFprobe metadata extraction. The core is independent of FastAPI and rendering. |
| Renderer (`backend/reelio_render/`) | FFmpeg render planning, ASS subtitle composition, MP4 output, and background job status. |
| Motion renderer (`renderer/`) | Trusted React/SVG compositions, frame evaluation, and a local Remotion Node worker. |
| Transcription (`backend/reelio_transcribe/`) | Bounded local audio extraction and faster-whisper inference jobs with an independent transcript cache. |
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
  and PySceneDetect for scene boundaries. faster-whisper now runs locally
  in the transcription worker. Playwright and Chromium will support website capture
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
| Typography | Implemented. Transcribe speech, generate source-linked captions, and edit and style text. |
| Motion | Implemented. Parameterized graphics, keyframes, presets, and picture transitions. |
| Audio | Arrange and mix sound, music, and narration. |
| Camera | Reframe, pan, and zoom within shots. |
| Visual | Apply looks, filters, effects, and other visual adjustments. |
| Scene | Compose editable canvas scenes and sequence them with footage. |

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

## Typography and transcription

The optional faster-whisper runtime uses CTranslate2 CPU INT8 by default
and supports optional CUDA. The API manages one background transcription
job at a time. The worker opens imported media read-only and gives FFmpeg
a seekable descriptor restricted to approved formats. FFmpeg extracts
mono 16 kHz PCM with source-relative timing. A bounded subprocess runs
faster-whisper on that PCM. It uses local model weights unless a request
explicitly allows a download. Media never leaves the device for inference.

A versioned JSON transcript stores detected language, source-time
segments, and word timings under the project transcript directory.
Cache identity includes the asset, its byte digest, model, and requested
language. Transcript corrections are atomic and revision-checked
independently of the timeline. They clear the affected word timings and
leave existing caption elements intact.

The timeline accepts an optional `text` collection with an empty default
for previous manifests. In-timeline titles use absolute timestamps.
Generated captions store source timestamps and an asset UUID. Resolved
occurrences are derived by intersecting each caption and its word
intervals with every clip's source range, then translating to timeline
time. Splits create new occurrences as needed. Moves and ripple edits
shift resolved occurrences, and deleting a clip removes its occurrence
while leaving the caption definition available for future uses of the
asset. Typography operations use the same revision lock, atomic
manifest replacement, and history as Cut.

Styles and presets live in the core. The renderer resolves visible
occurrences from the accepted project revision and emits UTF-8 ASS.
Positions are normalized to the output dimensions and font size scales
from a 720-line reference. The ASS writer escapes user text and
generates timed colour events for keyword highlighting and stepped
karaoke. Libass draws subtitles with installed fonts and fallbacks.
For visible text, the final video pass burns the ASS track into the
MP4. Audio follows the existing AAC path. Projects with no visible
text retain the stream-copy mux path.

The MCP adapter requests transcription and edits through the same
loopback API. It can generate all captions with one tool call and reads
transcript text only when asked. The browser presents an approximate
caption preview and uses export playback to show the libass result.

## Motion and picture transitions

The timeline's optional `motion` and `transitions` collections default
to empty for older project documents. Motion elements store dimensions,
anchors, transforms, styles, typed component properties, animation
primitives, and relative keyframe offsets. Edits use the authoritative
revision lock and the shared undo history. Python validates every
property before the renderer sees it. Agents can select approved
components and imported image IDs.

Transitions reference two touching clips on one track. Their centred
windows must fit within both clips. A Cut command that would invalidate
a transition fails atomically. When rendering, FFmpeg captures the
last outgoing and first incoming normalized frames. Remotion applies
the transition to the adjacent held edge image over the current clip.
There is no overlap or shift in the underlying timeline. Source audio
continues at the existing cut, and ASS captions retain their times.

The export worker converts the accepted project snapshot into a
versioned typed manifest for the controlled Node entry point in
`renderer/`. Only the normalized transparent images and edge frames
required by the job are staged as local assets. Remotion bundles a
fixed React/SVG composition and captures transparent PNGs using a
local Chrome or Chromium. It converts frame indexes to time using
the project's rational frame rate and stable integer-microsecond
sampling. Layers order by layer number and element ID.

Only frame windows containing graphics or transitions are captured.
FFmpeg streams the PNG sequences over the normalized video, applies ASS
above the graphics, and muxes the existing AAC audio. With no visible
motion, FFmpeg follows the previous export path. The lower-resolution
preview uses the same rendering pipeline so it includes transitions,
caption layering, and audio. The worker has a bounded deadline and
reports preparation, frame rendering, and final encoding progress.
Intermediate assets and frame sequences live in the export job's
temporary directory. Rendering failures never publish a partial MP4.

## Audio Engine

`Timeline.audio` is an optional schema v1 extension. Legacy documents omit
the field and retain the original export audio path. The mix stores
independent role-based tracks, source settings and a ducking route alongside
picture, caption and motion edits. The store validates the entire timeline
and commits each revision atomically. Undo and redo restore the whole mix,
including effects added by a skill.

Audio clips have integer-microsecond source and placement times, with an
optional loop duration and phase. Splitting preserves loop phase, gain
automation and outer fades. Clips on the same track are exclusive. Clips
on different tracks can overlap. Attached sound follows picture time.
Detachment copies the source range and placement to an independent clip
and suppresses embedded audio for that picture clip. Further picture edits
leave detached placements at their absolute timestamps. A picture split
inherits suppression on both halves. Picture deletion can leave an
independent audio tail, which exports over black. Captions keep their
existing picture/source timing.

Analysis uses FFmpeg's first audio stream, decoded as bounded 8 kHz mono
PCM to temporary storage. It measures 20 ms RMS and peaks, emits a
192-bin maximum amplitude envelope and estimates beats from recurring
onsets. Results are kept in a bounded process cache keyed by source path,
file size and modification time. The audio analyzer shares the heavy-work
slot with transcription, silence detection and exports.

Export uses the existing revision snapshot, scheduling, process control
and motion reuse. Source audio remains sample-aligned with the picture
segments. Independent inputs are decoded once to 48 kHz stereo float PCM.
Per-clip processing applies enhancement, automation and fades before
placement into sparse track files. For looping, bounded streaming repeats
the trimmed PCM with the stored phase and applies fades over the whole
placement. Denoising compensates for the filter's fixed 25 ms delay.
Audio and picture use separate FFmpeg filter graphs so picture format changes
cannot reset the audio clock or the ducking state. The audio graph applies
track gain, sidechains music from the selected dialogue input, mixes active
tracks and limits peaks before a single AAC encode. Audio uses the existing
disk, RAM and cancellation checks and introduces no Chromium workers.
Audio previews share the queue and drop picture effects, captions and
transitions before rendering.

The [Phase 6 verification in the README](../README.md#phase-6-verification)
records measured synchronization, ducking, media integrity and Eco render
costs for the synthetic demo.

## Camera Engine

Camera effects and the optional output aspect are schema v1 timeline fields.
Older projects omit both fields. Each effect has a unique ID and a target
picture clip, a base transform, normalized source crop and anchor, optional
tracking settings, and up to 96 eased keyframes. Its window uses integer
source microseconds. Trimming and moving retain the trajectory in source time.
Splits and Clean Cut derive independent clip effects from the same trajectory.
Deleting the clip removes its effect. Placing the same asset again starts a
separate clip with its own framing. Camera edits share the timeline revision,
atomic persistence and undo/redo transaction with every other engine.

The output aspect determines the project's effective render dimensions.
Source regions and subject boxes use normalized source coordinates.
FFmpeg samples the trajectory on the normalized picture frame clock,
clamps each crop to the source and applies a safe inner crop after rotation.
It writes dense filter expressions to the existing job's temporary directory.
Remotion transition plates sample the reframed first and last clip frames.
Motion windows composite on top next, then ASS captions. The isolated audio
graph retains the original sample clock. Mixed RGB and RGBA transition plates
are normalized to one format without resetting their overlay frame clocks.
Camera transforms use the existing picture preparation and slot. The regular
preview renders the selected revision at reduced dimensions. Audio-only
preview and source proxy generation omit camera operations.

Tracking uses the shared heavy-work slot with one active job. Eco, Balanced
and Performance downscale the analysis to a longest edge of 384, 480 and 640
pixels respectively. Sampling accepts 100 ms to 2 s intervals, with an upper
bound of 480 frames per request. FFmpeg decodes grayscale samples to temporary
storage. OpenCV uses one worker thread in that slot. Detection associates
nearby boxes, rejects low confidence results and builds an editable trajectory
with smoothing and a velocity limit. Selected-region tracking uses a luminance
template. Results live in a 16-entry process cache keyed by source identity and
analysis settings. A restart clears the cache and keeps saved camera edits.
Analysis supports progress, cancellation and temp-file cleanup.

Camera audio accents reuse source-relative Audio Engine beat, transient and
activity timestamps. The edit maps them to the target clip's source window,
filters them by a confidence threshold and minimum spacing, and emits ordinary
editable keyframes. The optional camera algorithms avoid GPU and external
inference dependencies.

## Visual Engine

`Timeline.visual` is an optional schema v1 extension. A revision can contain
a project grade, per-clip grades, content-addressed 3D LUT references,
ordered effects, one foreground mask per clip and depth assignments for
text and motion elements. Effect bounds and keyframe offsets use integer
source microseconds. Trims and moves preserve source clocks. Split and
Clean Cut derive clip-local records. Clip and graphics deletion prune
their assignments. Visual changes share the existing atomic revision
and undo/redo machinery.

FFmpeg normalizes each source segment to the output clock and applies
camera framing. It then applies the global and clip grades. Each grade
processes levels, exposure, contrast, saturation and gamma, colour
balance, sharpening and the imported LUT in that order. Timed visual
effects follow in layer order. Masked background blur and replacement
preserve a copy of the graded subject. The final picture graph composites
behind-subject Remotion and ASS artwork first, restores the masked
foreground, overlays regular motion and transition artwork, then burns
in the front ASS track. Motion depth uses separate active-window
manifests with a shared Remotion bundle, browser and frame budget. Existing
transition plates use the processed clip edges, and
transition artwork remains in the front motion composition. The separate
audio graph retains its sample clock through this ordering. Legacy jobs
retain the ordinary picture and motion paths.

Visual analysis samples up to 24 downscaled RGB frames and caches a
compact project-independent summary by local source fingerprint and time
range. Auto correction produces fixed values for the clip, avoiding
framewise colour changes. LUT import validates finite values, size and
sample counts, writes canonical text atomically and pins it by digest.

Mask preparation shares the heavy-work slot with Camera, transcription
and export. The optional MediaPipe model runs through a single LiteRT CPU
interpreter. Raw source samples and mattes are processed from disk in
bounded frames. The 256 MiB per-project cache keys masks by local source
identity, timestamp range, mode dimensions, model checksum and mask
settings. It stores sampled grayscale mattes. A temporary lossless
FFmpeg mask stream samples the same frame grid and camera transforms as
the picture. Cancelling analysis or export reclaims temporary files.
Low-confidence samples hold the prior matte briefly. The explicit
original-picture fallback keeps a full-opacity source mask until
confidence recovers. The error fallback stops the job with a readable
message. Person weights are provisioned only through an explicit opt-in
command.

## Rendering and distribution

At submission, the renderer validates an immutable timeline revision
and prepares an ordered render plan for the first picture track and the
independent audio mix. It rejects clips on any additional picture track,
unsupported media types, overlap, unsupported output settings, and clips shorter than an output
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

Remotion uses a proprietary, source-available license. Current
terms offer free use for eligible individuals and teams of up to
three people, among other qualifying uses. Commercial video-editor
automation for an ineligible organization requires the applicable
Company or Enterprise license. Review usage reporting and distribution
obligations before shipping. Reelio's parameterized compositions
keep executable Remotion code under application control. Review the
license of bundled FFmpeg builds and codecs separately.
[Remotion terms](https://www.remotion.dev/docs/terms) ·
[Remotion license FAQ](https://www.remotion.dev/docs/license/faq) ·
[FFmpeg legal information](https://ffmpeg.org/legal.html).

Linux is the initial development target. Tauri is planned for future
desktop packaging. Reelio uses local services, stdio MCP, system
FFprobe and FFmpeg, optional on-device speech inference, and a local
Remotion browser renderer.

## Scene Engine

`Timeline.scenes`, `Timeline.brand` and `Timeline.storyboard` are optional
additions to the existing manifest. Scene, layer, storyboard and brand
records carry schema version 1. The store checks the caller's revision,
validates project-owned asset references and writes scenes, brand, storyboard,
and undo/redo history in one atomic replacement. A multi-command scene edit,
storyboard build or scene skill advances the shared timeline by one revision.
Captured media imports are persistent assets and do not advance the timeline
revision. Undo rolls back scene placement and leaves the capture available
in the asset library.

A scene occupies a half-open interval of integer timeline microseconds.
Scenes can overlap picture footage and other engines' absolute tracks.
The scene strip is exclusive. Layer order is bottom to top and groups are
named selections for layout. The layer anchor is the point used for alignment
or even distribution. X, Y, dimensions and anchors are percentages of the
scene canvas. Clipping insets are fractions of the layer bounds. The scene
canvas is fitted proportionally to the selected output aspect. Layer
keyframes interpolate on a content-relative microsecond clock using the
Motion Engine's easing. Device mockups use original React/CSS frames,
optional local screen media and bounded Y-axis rotation.

Moving a scene preserves its authored local time. Splitting keeps the left
scene ID and allocates new scene and layer IDs on the right, while both
windows reference the original content clock. A resize keeps the start
and authored content. Shortening hides the tail and lengthening exposes
it again. Duplication appends a separate editable copy. Deletion leaves a
gap. Explicit reordering packs scenes from the earliest existing scene
start and leaves independent tracks as placed. An entrance transition
ends within the receiving scene and does not change total duration.
A touching previous scene supplies its held last appearance for a
crossfade, wipe or slide. A gap exposes the underlying footage or black.

The fixed-revision export still normalizes primary picture and sound first.
Cut ranges, Camera framing, and existing Visual grades, effects and masks
process primary footage. The existing depth pass composites behind-subject
graphics and restores the foreground. The front Remotion composition draws
picture transitions, then scene backgrounds and ordered scene layers, then
global motion. FFmpeg overlays the Remotion output and burns front ASS captions
last. Empty-canvas spans receive the existing black gap input under Remotion.
A transparent scene can reveal underlying footage. A scene video uses a
bounded source range staged locally by FFmpeg, and Remotion samples its staged,
silent frames. A trimmed video layer holds its final picture after its source
range. Scene audio layers translate into the existing Audio Engine graph with
the same sample clock as footage. Layers can overlap on separate mix tracks.
Standalone scene preview renders the chosen scene and its layer audio. Use
the whole-project preview to include surrounding footage and global edits.

Exports and previews share the existing queue, profiles, cancellation,
resource checks and frame window budgets. The transparent frame cache keys the
composition, frame clock, output size and local asset bytes. It can reuse a
previous frame pass at the same dimensions; final encoding still runs. Render
resolution changes only for previews or an explicit output setting. Project
footage and captured source files are opened read-only for render.

### Browser capture boundary

FastAPI records a time-limited, one-use approval tied to the concrete URL,
viewport, operation list and project. Captures claim the same heavyweight
work slot as export, tracking and segmentation. Each capture starts a
sandboxed installed Chromium and one ephemeral Playwright context. The
browser is reused throughout that job. Cookies and browser state are dropped
on close. Routes accept the typed interaction vocabulary only. Selector input
is passed as data. Fixed internal scripts supply indicators and sample styles.
Popup windows close, service workers and WebSockets are blocked, downloads
are disabled, and the browser's network path uses a local restricted proxy.

The proxy checks HTTP destinations and HTTPS tunnel authorities, resolves
them once per connection, rejects nonpublic answers and connects to the
validated numeric address. Chromium retains normal HTTPS verification.
Redirects and resource connections pass through the same proxy policy.
A configured development capture can reach only its exact HTTP loopback
origin. The same restrictions apply to navigations requested by website
content. The capture plan authorizes explicit clicks. The service provides
no authenticated-session reuse, access-control bypass or script tool.
Browser content and sampled styles are treated as data.

Capture has a 65-second job deadline, up to six screenshot outputs and one
recording per job, bounded geometry and a 128 MiB network budget. Full-page
and element captures use a fixed clip within 2,400 pixels per edge and
4 megapixels. Desktop/mobile presets use 1× capture scale. Custom viewport
width and height are bounded at 1,920 × 1,200. The temporary recording frame
budget is 96 MiB. Captures publish their probed media and project references
as one import after collection finishes.

Browser recording takes Chromium compositor snapshots during the approved
actions. The recorder samples the most recent available image on a monotonic
15/20/24 fps clock and holds frames when Chromium has produced no replacement.
The MP4 begins at source time zero. A scene layer maps that source offset to
its scene-relative position, and export samples it on Reelio's rational output
frame grid. Browser event timing depends on host scheduling and live site
behavior. Use screenshot and Reelio keyframes for exact output timing.
Recorded browser sound and authenticated profiles are outside this workflow.

## Intelligent clipping

Clipping uses the authoritative FastAPI process and the existing heavyweight
job slot. Source media is streamed to an owned file. Large editor imports
use resumable 8 MiB writes with explicit offsets. The final import probes
the existing staged file and moves it into project media. Each generated
short has its own UUID, settings, manifest and history, with immutable media
hard-linked from the source project on the same filesystem. Project
creation publishes a staged directory atomically. A retry of the same
candidate and editing plan returns the existing short. A changed source
fingerprint invalidates generation and analysis resume. Existing projects
require no manifest migration.

A project-local SQLite workspace stores input attachments, requests,
completed chunks, transcript cues, candidate revisions, custom styles,
short receipts and batch export states. An analysis snapshots its input
attachments when it is created. A worker processes each selected recording
in 60-second source-time intervals. It decodes audio in bounded PCM chunks
and samples one low-resolution grayscale frame per second. Audio activity,
peaks and transients reuse the Audio Engine calculations. Frame-difference
events estimate visible changes. Optional OpenCV face samples provide
normalized centers for a conservative camera trajectory. The Camera Engine
renders that trajectory, with centered framing when samples are missing.

The existing Whisper worker logic provides local word timestamps. Clipping
keeps one model process resident for a job and supplies one bounded WAV at
a time. Cancellation stops the FFmpeg or speech process between committed
checkpoints. Signals and silence are saved before transcription. Cue
insertion, chunk completion and job progress commit together. After a
restart, a previous owner's incomplete job is shown as interrupted.
Resume rechecks the source fingerprint and skips complete work. A source
range never crosses an unfinished analysis gap. Transcription is optional
and sample timing near Whisper chunk edges can lose context.

Feature extraction is deterministic and lexical. It estimates sentence,
paragraph, question/answer and topic boundaries from timestamped words,
punctuation and pauses. Candidate windows combine speech cues, regular
coverage, high-activity points, optional chat spikes, and user marks.
Boundaries snap near complete cues where available. Candidates with
insufficient activity are omitted. Ranges sharing at least 60% of the
shorter interval are deduplicated per recording. Weight-adjusted component
scores are stored apart from editorial recommendations. MCP can query a page
or a time slice of transcript data and send an editorial rank, title,
description, hook or style without rewriting the measurements.

Short production plans through Cut and projects source-aligned words through
Typography. Conservative pacing keeps the boundaries inspectable. Motion
generates optional headlines and transition layers. Audio mixes source and
imported music, applies dialogue processing, and can duck music or add an
accent. Camera applies portrait framing. Visual applies optional looks and
background treatments; opt-in person masks use the existing segmentation
implementation. Scene adds bookends and artwork, including a visual canvas
for audio-only recordings. All resulting records are ordinary shared
timeline edits. Export validates the complete short at the selected frame
rate and portrait resolution.

The batch worker delegates every item to the existing fixed-revision export
queue. It persists each result independently. Batch cancellation can target
one item. A failed or interrupted item can be retried without rebuilding
successful outputs. Completed MP4 playback uses the persisted export ID, so
a service restart does not lose batch history. Optional thumbnails are
extracted from the rendered MP4 and respect the shared heavy-work slot.

## Phase 11 Director sessions

The Director coordinates existing engines from FastAPI. The browser and MCP bridge use the same project-scoped API. A deterministic recipe can be authored entirely in Reelio. Claude Code and Codex translate user intent into typed briefs and plans when external reasoning is desired.

- Each project stores Director sessions and reference measurements under its owned `director/` directory. A session retains the validated brief, up to 12 plan versions, stage receipts, output references and feedback. The project manifest owns the authoritative timeline and its existing undo/redo history.
- A plan targets a specific timeline revision and names its source and reference roles. Preflight simulates typed operations in memory and checks dependencies, source ranges, output configuration, overlaps, resource limits and locally available render inputs. Approved edit stages commit as one timeline history entry. The project writes the stage receipt and timeline change atomically, so a restart between the project write and Director update can reconcile the committed revision.
- Startup recovery reads the durable session. An abandoned running state becomes interrupted on read. Resume keeps completed stages and checks the latest expected revision before a new mutation. A crash after a render publishes its MP4 can resume inspection from that file. Podcast production reuses Phase 10 analysis, candidate and child-project stores.
- Stage approvals are explicit and tied to a plan and stage. Frame grants are separate, single-use, expire after three minutes and authorize selected JPEG samples only. The local editor can display images and downloads directly. MCP receives textual metadata and does not expose an automatic media upload path.
- Reference analysis uses bounded FFmpeg picture and audio samples. Eco records visual activity and skips optical flow. Balanced and Performance use optional OpenCV for global-motion and zoom estimates. A cache key covers the imported asset, sample configuration and selected transcript. The local style library persists versioned profiles across projects.
- Technical inspection checks stream resolution, rate, duration, frame count and audio clock, plus sampled black frames, audio peaks and silence. Preflight adds findings on caption timing, safe areas, timeline gaps and renderable engine state. Reference comparison includes sampled colour and audio levels and authored shot timings. Container stream alignment gives no evidence about lip sync within source footage.
- Heavy reference analysis, transcription, clipping, rendering and inspection use the existing hardware lock. Eco has a smaller memory reserve for its bounded single-worker stages. Final output keeps the requested dimensions and clock. Preview dimensions follow the existing mode limits.
- Timeline undo and redo apply to successful edit transactions. Cancellation, failure and undo leave completed captures, child projects, frames and renders on disk. A failed stage records its error and can be resumed or superseded by a new validated plan.

## Phase 12 local production boundary

FastAPI accepts numeric loopback and localhost authorities and checks a browser's Origin and Fetch Metadata before dispatch. Vite proxies the editor's same-origin requests without rewriting its Host and disallows framing. Request bodies and upload concurrency are bounded separately. The stdio bridge caps responses and optionally restricts the project set. A Director-only launcher hides direct editing and import tools. MCP-authored edits and final exports require editor-issued stage grants. Browser image grants and capture approvals remain separate capabilities.

Website capture uses an isolated Chromium context and a pinned-address proxy. Both authorize only the initial origin and explicitly approved navigation origins. The development exception is restricted to a dedicated loopback fixture port. The browser closes before the recording encoder starts.

The POSIX project root holds a writer lease for the API process lifetime. Project manifests publish through a file sync and atomic rename, followed by a directory sync where supported. The integrity endpoint checks schema, asset availability, imported file identities and Director receipt revisions. Manifest corruption in one project does not block discovery of other projects. Startup collects only recognized generated staging directories older than 24 hours. Resumable recordings remain until the user finishes or explicitly discards them.

Playback and proxy identity comes from probed media and source file identity. Motion caching includes render inputs, renderer code and locked dependency metadata. Provably static artwork renders one image and reuses its bytes for every frame. Preview reuse keys include output settings and file identities. The motion and mask caches have adjustable MiB budgets. Finished renders and source assets remain available independently from cache eviction.

The `/api/diagnostics` endpoint shares a redacted JSON snapshot of resource and dependency availability. Job completion logs include the operation kind, identifier, terminal status and elapsed time. No source names, transcript text or project paths are included in the diagnostic download. See the [audit](production-audit.md), [dependency inventory](dependency-inventory.md) and [release-readiness report](release-readiness.md).

### Local audio analysis performance

The PCM analyzer decodes fixed-size blocks with Python's binary unpacker and scans activity intervals without copying the full list of window measurements. In five alternating runs on a Linux x64 workstation, the median analysis pass for a synthetic eight-minute mono 8 kHz pulsed recording fell from 0.343 s to 0.238 s. The before and after reports matched field for field. This measures the PCM analysis pass after decoding. FFmpeg decode and render times were outside the measurement.
