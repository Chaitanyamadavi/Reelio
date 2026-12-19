# Multi-Agent AI Director

Open a project and choose **Workflows → New AI Director production**. Select one to four imported videos in playback order. Use an empty timeline or a single full-length clip from the selection, starting at zero. The Director can replace that starter clip in the same undoable edit. It stops if it finds existing treatments, trimmed clips or an assembly.

Try this brief on five seconds of footage with audio.

> Make a quick cinematic 4-second edit titled "Dawn Ride at the Harbor" with clear audio.

Select **Guided**, keep the two title refinements and choose **Models by role → Story and screenplay → local-summary**. Start production and review the text sent to the local summarizer. Review the proposed story, the validated timeline operations and the encoded preview at separate checkpoints. The final approval produces a downloadable MP4. Publishing preparation generates metadata for review. It never uploads the result.

## Operating modes

| Mode | Stopping points |
| --- | --- |
| Plan only | Stops after the Director dry run. Submit a new request to execute the idea. |
| Guided | Pauses before the editing agent proposes shots, then before applying the edit and exporting. |
| Assisted | Proposes and validates the edit, then waits for separate edit and export approvals. |

Every model invocation needs its own editor approval in every mode. Configure enabled profiles under **Models and usage**. Without a profile, each role uses local rules. These recognize numeric durations in seconds or minutes, quoted titles after “titled”, “called” or “named”, quick or measured pacing, reverse order, clear audio, speech focus and named grades. Unrecognized instructions may have no effect. Review the proposed operations. The default runtime is the shorter of 20 seconds and the available footage. Supported requests span 0.5 to 900 seconds within the available media. Use a supported Director aspect at even dimensions up to the 4K budget.

## Execution and authority

[Production contracts](../backend/reelio_workflow/production.py) compile to a fixed, versioned [workflow](workflow-orchestration.md). The server compares submitted agent graphs with the canonical task list, including all dependencies, model prompts and approval flags. Ordinary workflows cannot contain isolated agent actions. Each role receives typed inputs from its declared dependencies. No agent receives a filesystem path, general HTTP client, shell, credential, project store or approval token.

| Role | Inputs and decisions | Output and access |
| --- | --- | --- |
| Production planning | Brief, selected source durations, current revision and output settings | Shared project context and creative brief. Reads `get_project`. |
| Media analysis | Existing workflow audio activity or silent-video exposure analysis, source metadata | Ordered evidence and source cues. Reads `get_media_metadata`. |
| Story and screenplay | Brief and measured cues | Synopsis, ordered beats, optional dialogue suggestions and duration allocation. Short sources contribute only available time. |
| Video editing | Screenplay and pace | Bounded source intervals. Quick pacing can split one beat into opening and closing shots. |
| Audio design | Brief and audio availability | Original audio, normalization or speech enhancement proposal. |
| Visual composition | Story and project canvas | Title treatment and supported colour preset. |
| Quality evaluation | Proposed shots, sound and composition, then encoded preview | Director plan, validation and refinement history. Uses Director validation and render inspection. |
| Publishing preparation | Inspected preview, project context and story | Title, description, target dimensions, measured duration, revision and warnings. |

The [decision functions](../backend/reelio_workflow/agents.py) only transform typed data. The [trusted adapter](../backend/reelio_api/delegation.py) checks role permissions and uses the same scoped MCP client reads as the stdio tools against FastAPI in process, with no import roots. It calls the Director validator and inspector locally. Other roles have no tool grants. The workflow engine owns media jobs and commits. Model responses cannot add a tool, change the graph, select additional media or grant approval.

The quality step can shrink a title to fit an estimated safe area and extend its reading time. Each correction consumes one of zero to two passes. Unresolved issues stop the run before editing. The Director simulates the proposed stages and checks sources, timing, overlaps and renderability. After approval, the executor checks source hashes, validates again, simulates against the expected revision and uses the existing atomic edit receipt. A stale revision requires a new production. The preview inspector measures stream properties and samples frames and audio. Errors block publication. Warnings remain visible for human review. Export checks the inspected preview digest and the timeline and media fingerprint.

## Models and data sharing

Every role can pin an enabled `reasoning` profile. The [gateway](model-gateway.md) validates a `screenplay` response for story, including one beat per source and weights from 1 to 5, or a `recommendation` for other roles. Each role checks its allowed choices. Model-assisted dialogue is a writing suggestion. Reelio does not synthesize it into the soundtrack. Story and publishing also accept `summary` profiles. A profile pin limits the route to that ID, even with fallback enabled.

Summary tasks send the written brief. Reasoning tasks include role instructions and a small projection of preceding artifacts, such as target runtime, shot lengths and audio availability. The consent panel shows these facts. Reelio omits media bytes, filenames, identifiers and arbitrary upstream text from this projection. Anything typed into the brief is part of the request. External routes require explicit transmission consent. Workflow receipts and model cache entries stay in local storage and can include the brief and responses.

## API and MCP

Send a body like the following to `POST /api/projects/{project_id}/workflows/production` or supply it as `request` to the standard MCP tool `start_production(project_id, request)`. Substitute a project-owned asset ID and the current revision. Keep the request ID for retries of the same submission. The restricted Director-only MCP launcher retains its existing allowlist.

```json
{
  "request_id": "d20e5715-aa50-4b70-82b8-59006257da57",
  "revision": 1,
  "production": {
    "sources": ["1d40f247-81ce-445c-b007-826a36956839"],
    "instruction": "Make a quick cinematic 4-second edit titled \"Dawn Ride at the Harbor\" with clear audio.",
    "autonomy": "guided",
    "refinement_limit": 2,
    "models": {
      "story": { "profile": "local-summary", "capability": "summary" }
    }
  }
}
```

Use `get_workflow` for typed artifacts, selected models, approval state, attempts and errors. Page through `get_workflow_events` with its cursor, or use the workflow SSE stream. The editor shows the most recent 30 events. Pause, resume and cancel through `control_workflow`. Completed tasks retain their checkpoints. Models and MCP clients cannot approve operations. Cancellation leaves committed edits available for undo.

## Reproduce the browser demonstration

With the locked backend environment, Playwright, Chrome or Chromium, FFmpeg and FFprobe installed, run these commands from the repository root. Choose a fresh output directory for each run.

```sh
npm run build
backend/.venv/bin/python scripts/verify_multi_agent.py --output artifacts/director-demo
```

The [demo](../scripts/verify_multi_agent.py) generates a synthetic test pattern and sine wave in a temporary project. It drives the editor through the four approvals using the real local summary provider, then checks the revision, shot count, title, digest and media streams. It writes `production.mp4` and `production.json` with the workflow, events and probe data.

On the verification run, all 15 tasks ran once. The approved edit replaced one starter clip with two shots and advanced revision 1 to 2. The title changed from 40 to 31 pixels and from 1.5 to 1.84 seconds. The preview inspector sampled 16 frames with zero near-black samples and found no clipped audio samples. FFprobe measured a 640 × 360 H.264 export with 120 frames at 30 fps and four seconds each of video and AAC audio. FFmpeg decoded the entire file. The [integration tests](../backend/tests/test_production.py) cover multiple sources, permissions, stale approvals and controlled structured model responses. The [MCP test](../backend/tests/test_mcp.py) exercises plan-only submission over stdio.
