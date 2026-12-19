# Proposed Reelio architecture

**Recommendation for review.** Keep one local FastAPI process in charge of projects. Separate editing rules, workflow coordination and media execution inside that deployment. The first migration should remove Director's imports of HTTP handlers. The next should consolidate job admission and recovery. Phase 0 introduces no new runtime component or file format.

[Current system](current-architecture.md) · [Evidence](baseline-test-report.md) · [Risks](technical-debt.md) · [Delivery sequence](architecture-roadmap.md)

## What stays stable

- Existing project UUIDs, asset references, hard-linked Shorts sources, schema v1 manifests, integer microseconds, rational frame rates, revision checks and undo semantics.
- Browser routes, media ranges, MCP names, input validation, project scope, allowed roots, editor-only consent and separate approval for frame sharing. New internal records must confer no extra authority.
- Offline manual editing, optional models and agents, CPU encoding and explicit capture and outbound transfer controls. The launcher continues to own the process, installation generations and rollback.
- Existing FFmpeg and Remotion output paths remain the reference until replacement code passes the same fixtures. Keep one heavy job at a time while resource measurements cover only one workstation.

## Proposed dependency direction

```mermaid
flowchart TD
    UI[Browser and CLI] --> HTTP[FastAPI adapters]
    MCP[Scoped MCP adapter] --> HTTP
    HTTP --> App[Project and workflow services]
    HTTP --> Contracts[Versioned request and result models]
    MCP --> Contracts
    App --> Core[Timeline models and seven edit engines]
    App --> Ports[Storage, media and agent interfaces]
    App --> Scheduler[Local job coordinator]
    Scheduler --> Ports
    Files[JSON project store and SQLite repositories] -. implement .-> Ports
    Media[Probe, analysis, render and capture adapters] -. implement .-> Ports
    Agent[Local agent client adapter] -. implements .-> Ports
    Media --> Plan[Render plan and frame clock]
    Plan --> Core
```

Arrows show dependencies. FastAPI lifespan assembles concrete adapters and owns their shutdown. The runtime can migrate one operation at a time behind existing routes.

| Boundary | Owns | Enforced separation |
| --- | --- | --- |
| Contracts | Shared Pydantic command, result and error models, exported OpenAPI and generated TypeScript wire types | Importing contracts creates no router, job manager, browser, store or client process. MCP keeps its narrower projections. |
| Editing | Pure timeline transformations, timing, reference validation, history transitions and plan compilation | No HTTP types, global job state, FFmpeg invocation or disk writes. Supply measured observations explicitly. |
| Application | Project commands, read models, skill orchestration, clipping, Director stages, approval and revision policy | Both guided and manual edits call the same commands. A workflow never imports a FastAPI endpoint. |
| Storage | Single writer lease, atomic manifest replacement, snapshots, session documents, clipping workspace and job records | Only the project repository commits a timeline. Workers receive bounded inputs and write to job staging directories. |
| Execution | Admission, cancellation, progress and cleanup, plus adapters for FFmpeg, Remotion, speech, tracking, segmentation and capture | Each adapter reports resource needs and typed outcomes. Only the coordinator reserves the shared slot. |
| Presentation | UI state, local playback, polling, error display, scoped MCP pagination and CLI supervision | One browser client handles transport and polling. React preview primitives remain usable without importing the Remotion runtime. |

## Three operations that define the design

### Apply an edit

1. Validate the request and scope in the adapter. Translate a manual operation, skill or plan stage into the same typed command with an expected revision.
2. Load one immutable snapshot. Run expensive observation work outside the write lock. Carry source identities and observation versions into the command.
3. Under the existing writer lock, recheck revision and relevant identities, apply the pure change and atomically save timeline, history and any Director receipt. An already applied stage returns its receipt. A stale command returns a conflict and never silently rebases.
4. Return the new state. Refresh by project identity and modification token as well as timeline revision so media-only imports remain visible.

### Prepare a preview or export

Compile one immutable description of the cut, rational clock, audio sample count, caption intervals, layout, masks and motion windows. Keep monitor playback lightweight. For encoded preview and final output, use the same timing and layout rules and vary the explicit output profile. Test crop and caption coordinates after scaling. An explicit source proxy continues to bypass authored effects.

Key reusable artifacts by project, revision where applicable, source identities, resolved options, renderer version and relevant model versions. Check that a cached file still belongs to the expected output before reuse. A timeline edit invalidates a timeline preview. It need not invalidate a source-only proxy. Keep final files and Director evidence outside temporary eviction.

### Run and recover a job

Start with a local coordinator and a single slot. Retain today's immediate conflict response for interactive calls and sequential waiting for batch work. Distinguish a busy worker from a stale revision with a machine-readable reason while preserving HTTP status and existing human-readable errors.

- Store a bounded job record with project, operation, input identity, revision, state, progress, timestamps, result identity and safe error details. Keep credentials, grant tokens, transcripts and raw frames out of that record.
- Record queued, running and terminal states. Check cancellation before publishing. Reconcile a crash between artifact rename and receipt update by verifying the expected file and input identity. Mark ambiguous work interrupted. Resume only explicit, safe checkpoints. Never replay uploads, consume a new consent grant or repeat a committed edit on recovery.
- Keep session JSON authoritative for Director approvals and the parent clipping database authoritative for batch and review state. Link them to execution IDs. A job record cannot approve a stage or supersede a timeline revision.

## Storage and rollout choices

Retain project JSON with bounded history at first. Introduce a separately versioned local SQLite job index only after the coordinator handles every existing execution path and restart tests cover partial writes. Additive metadata can be rebuilt or ignored by the previous runtime. Avoid a second copy of the timeline in SQLite. Benchmark manifest parse, validation and replacement costs before changing the project format or lock granularity.

Ship contract extraction, coordination and recovery independently. Compare old and new read results against isolated fixtures, with only one path permitted to write or render. Roll back by selecting the prior adapter or CLI generation with the original manifests intact. Any later incompatible format needs its own backup, restore and downgrade test before rollout.

Distributed services, concurrent heavy workers, new editing tools, a new renderer and hosted multi-user operation are outside this proposal. The measured NVENC result supports retaining optional acceleration. It provides insufficient evidence for a GPU requirement or a higher concurrency default.
