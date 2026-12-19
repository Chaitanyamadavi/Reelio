# Persistent production workflows

Phase 1 adds background execution to the local FastAPI process. The editor and MCP client can disconnect while jobs run. Keep the API running to make progress. After a restart, open **Workflows** and choose **Resume** on an interrupted run.

[Media intelligence](media-intelligence.md) adds `media_index` and `clip_speech` tasks. A selection can use ranked highlights as its input.

Model tasks are documented in [Unified model gateway](model-gateway.md). They require their own editor review and can consume the output of an import.

## Make a clip

1. Open a project with a video. Choose **Workflows → New clip workflow**, choose the video and a maximum length, and start the run.
2. Check the selected source interval before approving the edit. This appends to the existing timeline. Use an empty timeline if you want just the new clip in the output.
3. Inspect the encoded preview and approve the final export separately. Download the MP4 from the completed task. The inspector shows dependencies, attempts, progress, resource waits and the 30 most recent events.
4. To stop, use **Pause** to drain active tasks, or **Cancel workflow** to request cancellation. Cancellation is terminal. Committed edits, imports and completed outputs remain available. Timeline undo works as usual.

The UI binds an existing video. To exercise import of a new file, stage its bytes with `POST /api/projects/{project_id}/clipping/uploads` and `PATCH .../uploads/{upload_id}?offset=...` in chunks up to 8 MiB. Leave `initialize_timeline` false and give the import task the upload ID. The executor completes the upload with the existing media probe and project store. It accepts no filesystem paths or shell commands.

## Submit a workflow

Read the timeline revision from `GET /api/projects/{project_id}/timeline/state`. Substitute it, the upload ID and a fresh request UUID in the example below. POST this body to `/api/projects/{project_id}/workflows` or pass it as `workflow` to the standard MCP tool `start_workflow` with `project_id`.

```json
{
  "name": "Four second excerpt",
  "request_id": "5bf91cb7-08eb-4adc-9600-596c70b79995",
  "revision": 0,
  "parallelism": 2,
  "tasks": [
    {"id":"source", "action":{"kind":"import","upload_id":"3c95fa3c-2338-45a1-a917-1c99545dad92"}},
    {"id":"activity", "needs":["source"], "action":{"kind":"analyze"}},
    {"id":"clip", "needs":["activity"], "action":{"kind":"select","duration_us":4000000}},
    {"id":"cut", "needs":["clip"], "action":{"kind":"edit"}},
    {"id":"preview", "needs":["cut"], "action":{"kind":"render","mode":"eco"}},
    {"id":"final", "needs":["preview"], "action":{"kind":"export","mode":"eco"},
     "resources":{"cpu":1,"ram_mib":384,"gpu_mib":0},
     "retry":{"max_attempts":2,"backoff_s":1}, "timeout_s":1500}
  ]
}
```

Replaying the same definition and request UUID in the same project returns the original run, even if the timeline has since advanced. Changing the definition under that ID returns 409. A fresh submission with a stale revision also returns 409. If another editor changes the timeline before a write or render, inspect the new revision and submit only the remaining work as a new graph.

## Graph and artifacts

[Models](../backend/reelio_workflow/models.py) validate 1–32 tasks, unique IDs, dependency edges, acyclicity and action compatibility before scheduling. Declaration order is independent of execution order. Each task waits for all its predecessors. An executor receives the typed predecessor artifacts in `needs` order.

| Action | Dependencies | Engine and output |
| --- | --- | --- |
| `import` | None | Bind one `asset_id` or complete one `upload_id`. Record duration, audio flag and SHA-256. |
| `model` | None or one video import for sampling or transcription | Resolve a capability through the approved model profiles. Return a typed result or file receipt. |
| `analyze` | One import | Use Reelio audio analysis to find first activity. Sample exposure through visual analysis for video without audio. |
| `select` | One analysis | Produce a source range in microseconds. Use explicit `start_us` or the first activity with room for the requested duration, falling back to zero. Clamp the end to the media duration. |
| `edit` | Selections and, for later edits, the preceding edit | Append selections in dependency order with the cut engine. Optional `treatment.operations` uses Director's typed edit operations and validation. A treatment can edit the existing timeline without new selections. Commit one undoable revision. |
| `render` | Last edit, or none for the existing revision | Run ExportJobs in preview mode. Return the revision, input digest, job ID, MP4 hash and size. |
| `export` | One render | Check preview inputs and use ExportJobs at final output settings. Return a durable video receipt. |

For parallel selection, add another `select` node named `ending` with `needs: ["activity"]` and explicit `start_us`. Give `cut` the dependencies `["clip", "ending"]`. The two selections can overlap in execution. A single edit joins them. All project writes to the timeline form one chain. Edits and exports always wait for editor approval. Add `"approval": true` to any other task to require review there too. Each approval belongs to one immutable task in one run and survives retries.

## Interfaces

All routes below are relative to `/api/projects/{project_id}/workflows`. The [MCP adapter](../backend/reelio_mcp/workflows.py) uses the existing project-scoped HTTP client. Director-only discovery remains unchanged.

| HTTP | Standard MCP | Result |
| --- | --- | --- |
| POST collection | `start_workflow` | 202 and a run snapshot |
| GET collection with `offset` | `list_workflows` | Up to 50 recent summaries |
| GET `/{run_id}` | `get_workflow` | Definition, state, per-task artifacts and cursor |
| POST `/{run_id}/control/{command}` | `control_workflow` | `pause`, `resume` or `cancel` |
| GET `/{run_id}/events?after=0` | `get_workflow_events` | Up to 100 ordered log events after the cursor |
| GET `/{run_id}/stream?after=0` | — | Server-sent events with cursor IDs. Resume via Last-Event-ID. Reconnect on `reconnect` and fetch the snapshot on `idle`. |
| POST `/{run_id}/tasks/{task_id}/approve` | — | Same-origin editor check. MCP approval is denied. |
| GET `/{run_id}/tasks/{task_id}/video` | — | Completed MP4 with HTTP range support |

The editor check follows Reelio's trusted local desktop model. Browser origin and client headers do not authenticate arbitrary programs running on the same machine.

## Scheduling and recovery

The [scheduler](../backend/reelio_workflow/scheduler.py) starts under the API's existing project-root lease. Four background workers share a queue of ready tasks across projects. Set `parallelism` to 1 for sequential execution or 2–4 for independent branches. The default is 2. Analysis, preview and export still share Reelio's single heavy-media slot with existing services. A busy slot delays work without charging a retry failure.

Admission checks CPU affinity or logical CPU count, available RAM, and requested GPU memory against active reservations. Media tasks reserve at least the mode's thread count and 256 MiB for eco or 384 MiB for other modes. An explicit GPU request checks free MiB on NVIDIA device 0 via `nvidia-smi`. Missing telemetry counts as zero GPU capacity. With no available capacity the task waits and reports the reason. Reservations are estimates. Encoder acceleration follows the existing render mode and software fallback. A GPU reservation alone does not enable acceleration.

Timeouts begin at dispatch, default to 1,500 seconds and signal cooperative cancellation. FFmpeg stages receive the cancellation signal. A blocking operation may finish before it observes the signal. A committed edit is retained. Tasks get two attempts in total by default, with exponential delays starting at one second. Invalid edits and revision conflicts fail immediately. Resume resets the failed tasks' retry budget, preserves cumulative attempts and skips successful tasks.

The [journal](../backend/reelio_workflow/repository.py) stores run snapshots and ordered log entries in the same SQLite transaction at `<projects root>/.reelio-workflows.sqlite3`. Preserve this file together with the project directories when backing up a stopped instance. On startup the scheduler turns in-flight work into an interrupted run. A pending cancellation becomes terminal. Paused runs and idle approval gates stay put.

The [engine adapters](../backend/reelio_workflow/executors.py) handle gaps between project writes and journal writes.

- An upload ID identifies its published asset. A second completion finds the existing asset.
- Each edit uses a deterministic run/task UUID and the project store's atomic edit receipt. A retry after a lost checkpoint reads the committed revision.
- Preview and final jobs use deterministic output names and bind their inputs before encoding. Atomic MP4 publication allows a retry to recognize finished output. An incomplete encode restarts at the task boundary.
- Analysis, selections and preview receipts use a per-project content-addressed cache. Input keys incorporate source content hashes, dependencies and relevant options. SQLite stores typed objects by SHA-256. Preview hits also verify the MP4 bytes in the project's export directory. Final exports retain their own approved output. The journal, cache and retained files currently have no automatic eviction.

This covers new workflow executions on one local writer. Legacy standalone jobs retain their existing lifetime. External file replacement during processing and catastrophic storage loss are outside the transaction boundary.

## Repeat the crash test

Use the [development prerequisites](../README.md#development-prerequisites), Chrome or Chromium, and the Python capture extra. Choose a new output directory for each run.

```sh
npm run build
uv run --project backend --locked --extra capture python scripts/verify_workflow.py --output artifacts/workflow-phase1
```

The [verification script](../scripts/verify_workflow.py) generates five seconds of test video and a tone. It starts an isolated loopback API, stages the video, submits the same request twice and approves the timeline edit in headless Chrome. It kills that API process once the preview renderer reports activity, restarts with the same storage and uses the inspector to resume and approve export. A third instance serves the same output bytes after restart.

The script compares the four completed task records before and after recovery, verifies one imported asset, one revision and one timeline clip, checks the output digest, probes both streams and fully decodes the MP4. It saves `workflow.mp4` and `workflow.json` with the events, task receipts, interruption point, digest and media probe.

| Stage | Attempts | Result |
| --- | ---: | --- |
| Import | 1 | Checkpoint retained |
| Analyze | 1 | Checkpoint retained |
| Select | 1 | Checkpoint retained |
| Edit | 1 | Revision 1 retained |
| Render preview | 2 | Interrupted and resumed |
| Export | 1 | 4 seconds, 640×360, 120 H.264 frames at 30 fps and AAC audio |

[Workflow tests](../backend/tests/test_workflow.py) also exercise bounded retries, timeout handling, pause and cancellation, parallel admission, capacity waits, cache reuse, input replacement, stale edits and the loss of a checkpoint immediately after a project commit. The [stdio test](../backend/tests/test_mcp.py) calls all five tools.

## Phase 1 verification

The local checkout based on `416c528` passed 314 automated tests on 19 December 2026.

| Check | Result |
| --- | --- |
| Backend pytest | 255 passed, including 16 workflow cases and a real stdio workflow client |
| Frontend and renderer Vitest | 40 frontend and 9 renderer tests passed |
| CLI | 10 passed. The generated tarball includes the workflow package and both adapters. |
| Production builds, ESLint, Ruff and format checks | Passed |
| Offline architecture check | 104 Python modules, 172 API operations, 176 standard MCP tools and 26 Director-only tools |
| Recovery demo | Killed during video and audio preparation. The restarted API reported `interrupted`. All four earlier task records matched after resume. The final file passed full decode and a fresh-instance download comparison. |

A live capacity sample returned 12 logical CPUs, 1,331 MiB available RAM and 3,713 MiB free GPU memory. These readings vary with other processes. Admission tests use controlled capacity changes for each resource. The recovery demo uses eco mode and does not benchmark GPU encoding.
