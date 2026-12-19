# Reelio today

Phase 0 snapshot · 19 December 2026 · `a8b1639` · CLI 0.15.3

**Phase 4 update** — [Media intelligence](media-intelligence.md) adds a project-scoped multimodal index, seven highlight profiles, optional local CLIP search and range-only speech recognition.

**Phase 3 update** — The [Multi-Agent AI Director](multi-agent-director.md) coordinates eight roles through persistent tasks, model approvals and Director plan validation.

**Phase 2 update** — The [model gateway](model-gateway.md) routes typed inference requests and editor proposals, stores model profiles and usage, and checks task-specific consent.

**Phase 1 update** — [Persistent workflows](workflow-orchestration.md) adds a scheduler, SQLite journal, workflow routes, five MCP tools and an editor inspector. The inventory and measurements below describe the Phase 0 baseline. Existing standalone jobs still follow their original lifecycles.

**FastAPI is the only project writer.** Browser edits, agent edits and generated Shorts converge on the same versioned timeline. Most expensive media operations share one execution slot. A live browser preview and an encoded preview have different fidelity.

[Measured baseline](baseline-test-report.md) · [Technical debt](technical-debt.md) · [Proposed boundaries](proposed-architecture.md) · [Migration order](architecture-roadmap.md)

This map describes the working checkout. The older [architecture notes](architecture.md) include historical plans for components that now ship.

## Runtime and trust boundaries

```mermaid
flowchart TD
    Browser[React editor] -->|same-origin HTTP| API[FastAPI on loopback]
    Client[External agent client] -->|stdio| MCP[FastMCP]
    MCP -->|scoped loopback HTTP| API
    CLI[Node CLI and supervisor] -->|starts and stops| API
    API -->|editor automation| Agent[Local Codex or Claude process]
    API --> Workflows[Skills, Director, clipping]
    Workflows --> Store[ProjectStore and core edits]
    API --> Store
    Store --> Disk[Project JSON and media]
    Workflows --> State[Session JSON and clipping SQLite]
    API --> Jobs[Media jobs]
    Workflows --> Jobs
    Jobs --> Workers[FFmpeg, Remotion, speech, tracking, capture]
    Workers --> Files[Local artifacts]
```

- Development uses Vite on 127.0.0.1:5173 with an `/api` proxy to Uvicorn on port 8000 by default. The packaged service serves compiled assets and API from one origin. The CLI supervisor owns the service lifetime.
- `LocalBoundary` checks Host, Origin, Fetch Metadata and body limits. Native clients share the local user's trust boundary. The project-root lease assumes a single API process. Running multiple Uvicorn workers against the same root conflicts with this design.
- The raw Python MCP entry point can be unscoped. File import requires authorized media roots. The installed bridge requires project IDs and defaults to Director-only access without roots. Stage grants and frame-sharing grants are distinct, time-limited and single-use. The browser's optional agent workflow invokes an installed client for structured proposals. Client configuration determines where context goes.
- Capture contacts approved origins. Speech and segmentation have explicit model provisioning paths. Private YouTube upload is a separate confirmed operation. Local editing and rendering need no agent account.

## From import to export

1. **Ingest.** Under `/api/projects/{id}`, `POST assets?filename=…` streams bytes to temporary storage. The editor switches to `clipping/uploads` at 64 MiB in `Projects`. Shorts can use the resumable path even for small files. Chunks are limited to 8 MiB and total media to 16 GiB per file. MCP opens an authorized file and streams it to the API. FFprobe inspects the staged file. The store moves it into `media/<asset UUID>` and records metadata and filesystem identity in `project.json`. A plain import leaves the timeline alone. With initialization requested, an eligible first video can seed an untouched timeline.
2. **Analyze when needed.** Transcription extracts audio for a local worker. Clip analysis persists source fingerprints, chunk progress, transcript cues and signals in the source project's `clipping/workspace.sqlite3`. Candidate revision is separate from timeline revision. Selected candidates produce child projects with their own history and hard links to project-owned media. Layouts, reviews and batch records stay in the parent database.
3. **Edit.** `GET snapshot` returns a project and its timeline revision. `POST timeline/edits`, `timeline/batch`, engine routes and Director actions reach `ProjectStore._edit`. Under the write lock it reloads the manifest, checks the expected revision, applies and validates changes, then replaces the JSON via a flushed temporary file. Stale writes return 409. Cut batches allow 50 operations. Undo and redo hold up to 50 timeline snapshots per stack. Director can record the applied revision under an idempotency token. Asset-only changes need not advance the timeline revision.
4. **Monitor.** The editor reads project and timeline state separately. `ProgramPreview` maps the playhead to source microseconds, seeks media, approximates camera and text, and shares React scene and graphic components with the renderer. A source proxy improves decode compatibility. It represents one asset. Use an edited render to evaluate transitions, composite effects, burned captions and the mix.
5. **Render.** `POST motion/preview` or `POST exports` asks `ExportJobs.start` to load the requested revision. Other preview routes supply scene, audio, proxy, baseline or layout options. Landscape preview bounds are 640×360, 1280×720 and 1920×1080 for Eco, Balanced and Performance. Portrait swaps these bounds. Eligible previews reuse retained results after input and file identity checks. An occupied slot can return 409.
6. **Encode.** `build_plan` maps half-open microsecond ranges to a rational frame clock, inserts gaps and resolves captions, tracks and overlays. `render_mp4` prepares video segments and stereo PCM. Camera and grade filters run on the picture. When required, Node/Remotion renders transparent frame windows in Chromium. FFmpeg combines masks, overlays, ASS subtitles, Shorts layout and audio. Eligible single-segment captions use one picture encode. Performance probes NVENC and can retry with libx264. The temporary H.264/AAC MP4 is renamed into `exports/<job UUID>.mp4` after success.
7. **Review.** Clients poll `GET exports/{job_id}` and stream `exports/{job_id}/video` with range support. Closing MCP leaves API-owned work running. Ordinary job status lives in memory. Director has persisted versions, checkpoints, render receipts and optional technical inspection. Clipping batches have their own persisted item status and retry flow. A successful ordinary export does not run the entire Director inspection.

## Module inventory

Paths below are relative to their indicated roots. Names omit file extensions, package initializers and tests. The [baseline](baseline-test-report.md) covers the test and tooling surfaces.

### Browser and launchers

| Root | Modules | Responsibility |
| --- | --- | --- |
| `frontend/` | `index.html`, `vite.config`, `src/main`, `App`, `Landing`, `index.css`, `components/ui/button`, `lib/utils` | Mount, hash navigation, health, landing page, shared styles and controls |
| `frontend/src/` | `Projects`, `TimelineEditor`, `ProgramPreview`, `ExportPanel`, `lib/projects`, `lib/time` | Project selection, upload, Cut, playback, export polling, HTTP and time conversion |
| | `AudioEditor`, `CameraEditor`, `MotionEditor`, `SceneEditor`, `TypographyEditor`, `VisualEditor` and matching lowercase `lib/` modules | Engine panels, request types and preview helpers |
| | `AgentEdit`, `DirectorPanel`, `SkillPanel`, `WebsiteCapture`, `lib/director`, `lib/skills` | Guided edits, plans, approvals, skills and capture |
| | `ClippingWorkspace`, `TemplateGallery`, `landing-examples`, `assets/`, `lib/clipping` | Analysis, candidates, gallery, transcript input, resumable transfers and batches |
| | `GenerateShorts`, `ShortCategories`, `ShortSetup`, `ExistingVideo`, `ShortPlayer`, `ShortEdit`, `ShortMetadata`, `lib/shorts`, `lib/shortTemplates` | Source and treatment selection, generation, synchronized review, trim, captions, variants and delivery |
| `cli/` | `bin.mjs`, `common.mjs`, `runtime.mjs`, `supervisor.mjs`, `serve.py`, `mcp.mjs`, `bridge.mjs` | Commands, paths and leases, versioned installation, managed lifecycle, Uvicorn launcher, client configuration and stable stdio entry |

### Python packages under `backend/`

| Package | Modules | Responsibility |
| --- | --- | --- |
| `reelio_api` | `main`, `security`, `diagnostics`, `projects`, `editing` | Composition, lifespan, local boundary, health, imports, thumbnails, Cut and export endpoints |
| | `audio`, `camera`, `motion`, `scene`, `typography`, `visual` | Engine DTOs, commands, catalogs, specialized previews and worker access |
| | `clipping_uploads`, `clipping`, `skills`, `automation`, `director` | Upload drafts, Shorts, five direct editing skills, client-assisted edits and Director endpoints |
| `reelio_core` | `schema`, `models`, `errors`, `store`, `probe`, `resources`, `capture` | Version and time types, project validation, domain errors, file persistence, FFprobe, shared lock and capture policy |
| | `cut`, `typography`, `audio`, `camera`, `motion`, `scene`, `visual` plus `audio_models`, `camera_models`, `motion_models`, `scene_models`, `visual_models` | Seven engines, history, edit functions and typed timeline data |
| `reelio_render` | `jobs`, `control`, `errors`, `ffmpeg`, `subtitles`, `audio`, `camera`, `visual`, `motion`, `scene`, `shorts` | Scheduling and limits, plan compilation, media preparation, overlays, composition and encoding |
| | `analysis`, `visual_analysis`, `tracking`, `segmentation`, `visual_model` | PCM activity and beats, sampled picture statistics, subjects, masks and explicit model installation |
| `reelio_transcribe` | `models`, `jobs`, `worker` | Options, transcript editing and storage, extraction, faster-whisper CPU/CUDA inference |
| `reelio_capture` | `jobs`, `browser`, `network`, `fixture.html` | Approval and lifecycle, Playwright steps, network proxy and controlled test page |
| `reelio_clipping` | `models`, `repository`, `analysis`, `voice`, `candidates`, `highlights` | SQLite, chunk analysis, vocal signals, candidate CRUD and scoring, distinct Shorts ranking |
| | `broll`, `production`, `batches`, `youtube` | Insert placement, child construction, sequential output variants and private transfer |
| `reelio_director` | `models`, `catalog`, `agent`, `plans`, `sessions`, `reference` | Briefs, seven workflows, local client proposals, plan validation, execution, receipts, reference analysis and inspection |
| `reelio_mcp` | `__main__`, `server`, `client`, `audio`, `camera`, `clipping`, `director`, `scene`, `visual` | stdio flags, tool registration and filtering, scoped HTTP client and delegated tool groups. Cut, typography, motion and skill tools live in `server` |

### Renderer and support code

- `renderer/render.mjs` checks manifest limits and manages the bundle, browser, frames and status. `src/composition.tsx` registers Remotion. `motion.ts`, `graphic.tsx`, `title.tsx` and `scene.tsx` evaluate animation, graphics, fitted titles and scene layers.
- `reelio_render/{demo,audio_demo,camera_demo,scene_demo,visual_demo}`, `reelio_clipping/demo` and `reelio_director/demo` are executable examples excluded by the packer.
- `scripts/` contains `dev.mjs`, `pack-cli.mjs`, `benchmark_captions.py`, `render_{short_form_examples,skill_examples,story_context_example,template_showcase}.py` and `verify_{architecture,automation_experience,capture_performance,cli_install,cli_lifecycle,codex_workflow,longform,production,prototype,short_form_examples,shorts}.py`. Root npm scripts coordinate two workspaces. Python and Node dependencies resolve through `backend/uv.lock` and `package-lock.json`.

## Capability boundaries

| State | What a caller can rely on |
| --- | --- |
| Implemented | Local project persistence, revisions, history, seven editing engines, media probing, preview and MP4 export, Director plans and consent, clipping analysis and editable child projects, browser and stdio entry points |
| Partial or conditional | The monitor approximates output. Tracking, segmentation, speech, capture and animated composition depend on extras, models or a browser. Ranking is heuristic. CLI core setup omits optional engines. Agent proposals and private uploads require external credentials. |
| Missing from the current design | General multi-picture-track export, a durable cross-engine job queue, recovery of ordinary export status across API restart, a common generated browser/API contract and automated platform coverage |

The editable timeline can express more than the exporter accepts. The primary picture track requires video with known duration. Images and audio can instead participate through scenes and audio tracks. Export caps include 200 primary clips, two hours, even dimensions within the UHD pixel budget and a supported rate from 1 to 120 fps. The motion worker separately caps transparent work at 6,000 frames and eight billion frame-pixels. These limits apply before machine-specific resource constraints.
