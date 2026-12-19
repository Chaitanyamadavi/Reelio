# Unified model gateway

Open a project and choose **Workflows → New model workflow**. Try **Summarize text**, enter several sentences, then review the destination and approve the request. This works offline with the standard Python environment. Reelio starts without an API key, a running model server or an agent login.

**Models and usage** controls the shared profile list for this Reelio installation. Expand a profile to enable it, choose capabilities, set resource requirements or token prices, and move it to the front. Save changes before submitting work. Existing Codex and Claude editor actions stay pinned to the client selected in that editor. They use the gateway's validation and accounting with their existing authorization prompts, independently of the workflow preference list.

## Capabilities and setup

| Provider | Capabilities | Runtime and output |
| --- | --- | --- |
| Local NumPy | `summary` | An extractive summarizer ranks up to 128 sentences by latent semantic analysis using [NumPy SVD](https://numpy.org/doc/stable/reference/generated/numpy.linalg.svd.html). Its title comes from a source sentence. It requires no language model weights. |
| Ollama on loopback | `text`, `summary`, `reasoning`, `embedding`, `vision`, `video` | Install a suitable model separately, add its exact model tag and choose its capabilities. Reelio checks [model details](https://docs.ollama.com/api-reference/show-model-details) before [chat](https://docs.ollama.com/api/chat) or [embedding](https://docs.ollama.com/api/embed) requests. The default port is 11434. |
| Codex and Claude Code | `text`, `summary`, `reasoning` | Use the installed client's default model and login via [Codex noninteractive mode](https://developers.openai.com/codex/noninteractive) or [Claude Code programmatic mode](https://code.claude.com/docs/en/headless). The existing adapter disables tools, uses a temporary working directory and passes a response schema. These profiles are external and disabled by default. |
| Ollama HTTPS API | Supported chat capabilities, plus embedding and structured output on compatible deployments | Configure an approved HTTPS endpoint, tag and bearer key. For [Ollama Cloud](https://docs.ollama.com/api/authentication), select text or supported vision tasks. The hosted profile excludes embeddings and [structured outputs](https://docs.ollama.com/capabilities/structured-outputs). |
| Whisper | `transcription` | Uses the existing Reelio transcription engine with a cached tiny, base or small model. Install the transcription extra and provision weights separately. The result is a project transcript UUID. Positive GPU MiB selects CUDA. |
| Flite | `speech` | Requires [FFmpeg's flite filter](https://ffmpeg.org/ffmpeg-filters.html#flite). Choose an installed voice, such as `slt`. Text goes through a temporary text file. The result is a WAV of at most ten minutes. |
| ComfyUI | `image_generation` or `video_generation` | Runs one installed local graph per profile via [ComfyUI queue, history and view routes](https://docs.comfy.org/development/comfyui-server/comms_routes). Default port 8188. Outputs one PNG or MP4, up to 128 MiB. |

Only configure trusted loopback services. Keep Ollama local-only and use installed weights. Names containing `cloud`, advertised remote aliases and missing local metadata are rejected. A loopback address cannot guarantee that an arbitrary third-party server or custom node stays offline.

For ComfyUI, set `REELIO_COMFY_DIR` to a trusted directory outside the project library. Save an API-format graph as, for example, `poster.json`. Set the positive `CLIPTextEncode` node's text to exactly `REELIO_PROMPT`. Use one `SaveImage` output or one [SaveVideo](https://docs.comfy.org/built-in-nodes/SaveVideo) output configured for MP4. Set the profile model to `poster` and select one output capability. Provision all graph nodes and weights locally. Use only offline graphs with no remote nodes. The editor cannot submit arbitrary graphs. Cancelling a workflow stops waiting for the result. A job already accepted by a separate inference server can continue there.

## Provider-independent requests

Pass this body to the [workflow API](workflow-orchestration.md) or the existing MCP `start_workflow` tool. Choose the project's current revision and generate a UUID for each new run. Reusing the same request ID within a project returns the saved run.

```json
{
  "name": "Summarize footage notes",
  "request_id": "e01a9e98-5bf2-49f2-bbaf-d005fa4cb67d",
  "revision": 0,
  "tasks": [
    {
      "id": "summary",
      "action": {
        "kind": "model",
        "capability": "summary",
        "prompt": "A cyclist leaves the harbor at dawn. The cyclist climbs a quiet road. The road ends at a lighthouse."
      }
    }
  ]
}
```

- `text` returns a text object. `summary` returns a title and summary. For `reasoning`, choose a Pydantic `contract` of `brief`, `caption`, `direction` or `storyboard`. Invalid responses fail validation before checkpointing. Embeddings contain finite numbers.
- `vision` takes a project image UUID in `asset_id`. `video` and `transcription` accept an asset UUID or a single import dependency. Omit the prompt for transcription. Use the existing transcript API to retrieve the required text range.
- For vision, Reelio strips metadata and sends one JPEG. For video, it sends three chronological JPEG samples at 0%, 45% and 85% of the duration using the [vision message format](https://docs.ollama.com/capabilities/vision). Neither path sends audio, filenames or the original file. Sampling can miss short events.
- The inspector shows typed output, model ID, latency and a download link for generated media. Generation leaves the timeline unchanged.

## Routing, approval and storage

The [workflow models](../backend/reelio_workflow/models.py) import the [gateway contracts](../backend/reelio_gateway/models.py). The [service](../backend/reelio_gateway/service.py) resolves profiles and dispatches through a typed [adapter](../backend/reelio_gateway/providers.py). New model tasks require a separate review even when initiated through MCP. Approval binds the run and task, input and media hashes, settings and configuration version. The editor lists all eligible routes. If any destination is external, the user must explicitly authorize transmission to the listed destinations, including retries and fallback. Changes to the input media, credentials or routing invalidate previous review. Start a fresh request if an approved task's settings changed.

The [Multi-Agent AI Director](multi-agent-director.md) adds the structured contracts `recommendation` and `screenplay`. An optional `profile` ID on an inference request restricts routing to that enabled profile.

The first enabled match wins by default. With fallback enabled, the service tries compatible profiles in order on capacity, transport, availability or validation failures. External requests can consume quota even if the response is invalid. Cancellation stops further attempts. Local admission uses available CPUs, RAM and free GPU memory on NVIDIA device 0. Profile thresholds are operator estimates and share the existing heavy-media lock. An absent GPU reading counts as zero. Remote calls can run without a GPU.

### Optional credentials

Codex and Claude manage their own logins. Reelio never reads their login files. For an Ollama-compatible HTTPS endpoint, set `REELIO_MODEL_API_ORIGINS` to a comma-separated list of additional trusted origins without paths. The default is `https://ollama.com`. Redirects and HTTP proxy environment settings are disabled for inference HTTP calls.

Supply `REELIO_GATEWAY_KEY` at API launch through a secret manager. Use a stable [Fernet key](https://cryptography.io/en/latest/fernet/) kept separate from projects and backups. To generate a key once in a private terminal after installing backend dependencies, run the following command and save its output securely.

```sh
backend/.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Save a profile before entering its API credential. The password field submits to the local API for encrypted storage. Missing or invalid master keys disable key storage and use. Changing the profile's model or origin removes its existing key. The environment variable is a server secret. Keep it out of shell history, source control and browser configuration. Restart the service after changing launch settings.

`<projects root>/.reelio-models.sqlite3` stores the profiles, encrypted bearer keys, usage ledger and up to 256 cached responses. Only the credentials are encrypted. Treat the local database, workflow journal and project exports as private data. Cache keys include project, profile, typed input, media content and applicable graph or external settings version. A cache hit reports zero new cost and generated files are verified by digest. Disable caching when replacing weights under the same model tag or switching signed-in accounts. Disabling cache reuse does not purge existing receipts.

**Models and usage → Recent model usage** shows the last 100 attempts, status, latency, token counts and USD cost where available. Local cost is zero in provider charges. External cost comes from a reported amount or configured USD rates per million input and output tokens. Missing data remains unknown. Counts can include client context beyond the user's prompt. The ledger omits prompts, credentials, provider responses and transport errors. Providers may have their own retention policies.

### API boundaries

| Route | Purpose |
| --- | --- |
| GET `/api/models` | Read configuration, capability support and key presence |
| PUT `/api/models?version=N` | Update ordered profiles and policy with optimistic concurrency |
| PUT `/api/models/{profile}/credential?version=N` | Replace an API key with a plain request body over the local editor connection, or delete it with an empty body |
| GET `/api/models/usage?offset=0` | Page through the ledger |
| GET `.../workflows/{run}/tasks/{task}/destinations` | Review the disclosure, route order and approval digest |
| POST `.../workflows/{run}/tasks/{task}/approve` | Supply the current digest and explicit `allow_external` decision |
| GET `.../workflows/{run}/tasks/{task}/generated` | Download verified media from a completed model task |

Only the local editor can configure models and authorize tasks under Reelio's existing same-origin checks. Native processes running as the same OS user are trusted. Keep the service on loopback.

## Verification

After building the editor, use the backend environment with Playwright and Chrome. A new output path is required. The first command is offline. The second explicitly sends the synthetic cyclist text to a signed-in Codex client and tests local speech with Flite and a previously cached tiny Whisper model.

```sh
npm run build
uv run --project backend --locked --extra capture python scripts/verify_gateway.py --output artifacts/gateway-local.json
uv run --project backend --locked --extra capture --extra transcription python scripts/verify_gateway.py --remote codex --speech --output artifacts/gateway-live.json
```

The [browser check](../scripts/verify_gateway.py) submits identical workflow JSON in two disposable projects so the project-scoped idempotency key can be reused. It changes routing through the UI and verifies the external approval button is initially disabled. It compares the stored workflow definitions and validates both output shapes.

| Verified path | Observed result |
| --- | --- |
| Local NumPy summary | Title and summary in 122 ms |
| Signed-in Codex summary | Title and summary in 12,401 ms, 15,189 input and 42 output tokens. Cost unavailable. |
| Local Flite | 260,238-byte WAV in 369 ms |
| Local Whisper tiny | Project transcript receipt in 2,253 ms |

These are single observations. [Gateway tests](../backend/tests/test_gateway.py) also check approval scope, changed settings, resource fallback, cache hits, key handling, structured validation, embeddings, sampled video and generated media retrieval. Ollama and ComfyUI HTTP tests use controlled protocol responses. The Claude editor test substitutes the CLI response. There was no running Ollama or ComfyUI service, Claude installation or standalone API key in the test environment. The Ollama runtime download stalled and was discontinued. Only the four paths in the table have live provider results.
