# Multimodal media intelligence

Open **Workflows → Media intelligence**, choose an imported video and an analysis profile, then choose **Index video**. The local scan creates ranked highlights without speech recognition. A video without audio works too. The index belongs to the project and never edits the timeline.

## Discover and transcribe

1. Inspect the ranked clips, scene numbers, event labels, motion, audio levels and anonymous subject tracks. **Preview match** seeks to the evidence inside the proposed clip.
2. Search for a description such as “a quiet red scene”, words visible in a title, or previously transcribed speech. Leave the search field blank to rank highlights again. Check **Search all indexed videos in this project** for project-wide results. Changing the profile only changes ranking and boundaries.
3. Expand **Transcribe a selected range** under a preview or in the main panel. Adjust the start and end in source seconds and select a cached Whisper model. Approve the local task. The maximum range is two minutes. The resulting words, source timestamps, words per minute and question count are available in the workflow. Run the search again to include new speech. If you transcribe before indexing, the first index incorporates the saved transcript.
4. Use **Pause**, **Resume** or **Cancel workflow** as with other [persistent jobs](workflow-orchestration.md). A completed index stays searchable while a replacement is being built. Cached chunks let a resumed task skip completed intervals.

## Local setup

The standard backend uses NumPy, FFmpeg and FFprobe. It can extract frames, detect visual changes and salient subjects, analyze audio, build concept vectors and rank clips offline. Optional engines run locally. The index and transcription tasks do not send media to remote providers.

| Capability | Setup |
| --- | --- |
| Face detection | Install the backend camera or intelligence extra for OpenCV and its frontal-face cascade. |
| On-screen text | Install Tesseract with English data and make `tesseract` available on the backend PATH. Turn OCR off to skip this pass. |
| Clip transcription | Install the transcription extra and provision a local tiny, base or small Faster Whisper model through the existing transcription controls. The range worker disables downloads. |
| Deep visual search | Install the intelligence extra. Set `REELIO_CLIP_DIR` in the backend environment to a trusted local model folder and restart Reelio. Enable **Deep visual search** for the video and approve the index task. |

For a source checkout, install both optional Python extras with `uv sync --project backend --locked --extra intelligence --extra transcription`. The CLI includes them with `--extended`. The CLI does not bundle model weights, Tesseract or language data.

Deep mode uses the [quantized CLIP ViT-B/32 ONNX towers](https://huggingface.co/Xenova/clip-vit-base-patch32/tree/main/onnx) and the model's [image preprocessing parameters](https://huggingface.co/Xenova/clip-vit-base-patch32/blob/main/preprocessor_config.json). Provision the following files from one model revision, preserving the directory layout.

```text
REELIO_CLIP_DIR/
  tokenizer.json
  onnx/
    text_model_quantized.onnx
    vision_model_quantized.onnx
```

The [offline adapter](../backend/reelio_gateway/clip.py) center-crops and normalizes the frame and uses 512-dimensional normalized image and text vectors. Search uses cosine similarity. A missing or incompatible model blocks new deep indexing and leaves lightweight indexing available. If the text encoder cannot run, search can fall back to concept and lexical matches with a warning. No code or model is downloaded by the adapter.

## What is measured

- **Picture.** The [scanner](../backend/reelio_intelligence/engine.py) decodes a four-frame-per-second scouting stream in 16-second chunks at up to 384 pixels on the long edge. It retains a one-second baseline and additional frames around hard cuts and motion. The frame interval is finer in active stretches. Color histogram changes and differences between thumbnail pixels identify likely cuts. These are visual boundaries, not narrative scene labels. Sub-quarter-second events and gradual dissolves may be missed.
- **Composition and continuity.** Motion, edge contrast and foreground contrast produce a normalized saliency center and strength. The detector proposes frontal faces or a salient region. Nearby detections are matched by position and color distribution. Reappearance across cuts needs a closer appearance match. Tracks expire after 12 seconds without a match. Numbers are local to an asset's analysis. They cannot establish a person's identity. Similar-looking subjects, stylized faces and occlusion can cause mistakes. Shot labels estimate close-up, medium, group, detail, graphic or wide framing.
- **Audio.** Existing PCM and clipping engines measure energy in dBFS, silence fraction, voice-like modulation and impact cues at one-second resolution. Short windows can contain both speech and silence. A missing audio stream has null measurements. Speech activity is an estimate. Words and question counts come only from explicitly requested transcription. Question counts use punctuation. The system does not assign speaker identities.
- **Search.** Each retained frame has a timestamped binary concept embedding for measured properties including color, motion, framing, sound and events. The [ranker](../backend/reelio_intelligence/ranking.py) maps English descriptions into the same vocabulary and combines matching dimensions with OCR, transcript terms and optional CLIP similarity. Default search has a limited vocabulary. Deep search can retrieve broader visual descriptions. Scores indicate relative relevance. They are not probabilities. Treat recognized text as untrusted content.

## Profiles

All profiles share the measurements. The profile changes the weights for motion, cuts, voice, energy, faces, text and saliency, plus the amount of context before and after an event. Overlapping candidates are suppressed. Windows are clamped to the source.

| Profile | Main cues | Window | Lead-in |
| --- | --- | ---: | ---: |
| `anime` | Saliency, motion and transitions | 6 s | 35% |
| `movies` | Composition, faces and cuts | 10 s | 40% |
| `podcasts` | Speech, faces and vocal energy | 24 s | 30% |
| `gaming` | Motion, impacts and HUD text | 8 s | 55% |
| `sports` | Motion, sound and a strong subject | 12 s | 65% |
| `live-streams` | Speech and energy changes | 16 s | 50% |
| `educational` | Written material and explanations | 20 s | 20% |

## API and MCP

The standard MCP bridge exposes `analyze_media(project_id, request)` and `search_media(project_id, request)`. The restricted Director-only allowlist remains unchanged. Both tools consume the same request bodies as the project API. Use the project's UUID, an imported asset UUID and the current timeline revision.

Submit an index with `POST /api/projects/{project_id}/workflows/media`.

```json
{
  "request_id": "2452b297-50ba-464d-bb23-c31d73480b49",
  "revision": 0,
  "asset_id": "ef6fc4a7-e3ca-4a28-987b-8ed224a054e9",
  "action": { "kind": "media_index", "profile": "sports", "ocr": true, "deep": false }
}
```

Use the same endpoint and a new request ID with the following replacement `action` for a six-second local transcription. Times are integer microseconds and the end is exclusive.

```json
{ "kind": "clip_speech", "start_us": 4000000, "end_us": 10000000, "model": "tiny", "language": "en" }
```

Read the returned run with `get_workflow` and `get_workflow_events`. The media workflow imports an existing video reference and delegates analysis to a resource-scheduled worker. The editor grants approval for deep indexing and transcription. MCP cannot grant approvals. In a custom workflow, `media_index` takes one `import` dependency. A `select` task can take the index as its input and use the highest-ranked candidate. Subsequent edits still require normal validation and approval.

Search with `POST /api/projects/{project_id}/workflows/media/search`.

```json
{ "query": "find a quiet red scene", "profile": "movies", "limit": 10 }
```

Filter by `asset_id` for one source. For chronological records use `timeline: true`, one asset and optionally a `track` number. Continue from the last returned `end_us` with inclusive `after_us`. Pages contain at most 50 entries. Each result includes a source interval, match timestamp, evidence and any overlapping dialogue. Word timestamps refine the match when available.

## Persistence and verification

The project’s `visual/intelligence.sqlite3` stores source manifests and integrity-checked cache entries. Keys cover content hashes, timing, analysis versions and applicable model identities. Cache entries include chunk measurements, tracking state, detected faces, OCR, image and query embeddings, audio and range transcripts. Profile changes reuse the scan. A source fingerprint change excludes the old index until reanalysis. The SQLite database and workflow receipts may contain recognized text and visual descriptors. Keep them private.

Run `npm run build`, then use the [browser check](../scripts/verify_intelligence.py) with Chrome or Chromium, Playwright, Tesseract, cached tiny Whisper, and FFmpeg with Flite and drawtext. Add `--deep` with local CLIP configured. Choose a new output directory on each run.

```sh
backend/.venv/bin/python scripts/verify_intelligence.py --deep --output artifacts/media-demo
```

The script generates a 14-second fixture, indexes it before speech recognition, finds a quiet red scene and the visible title “MATCH POINT”, transcribes only 4–10 seconds, finds a spoken phrase and verifies the same result after an API restart. It saves the fixture and JSON evidence. [Backend tests](../backend/tests/test_intelligence.py) exercise cache reuse, continuity, profile ranking, range bounds, recovery and stale media. The real OCR and CLIP tests use installed optional engines.

### Verification results

The browser check ran with lightweight search and again with quantized CLIP. Both retained 26 frames across three scenes using the sports profile. Before transcription, the first quiet red match was at 0 seconds and OCR found “MATCH POINT” at 4 seconds. After Whisper processed the six-second selection, both searches returned “wonderful surprise” at 6.5 seconds. The match persisted across restart and the timeline stayed at revision zero. This synthetic fixture checks behavior and timing. It does not measure general accuracy on the seven content genres.

The regression run passed 296 backend tests, 45 frontend tests, nine renderer tests and 11 CLI tests. An additional 26 targeted workflow, intelligence and MCP checks passed after connecting ranked candidates to selection. The offline architecture check found 186 API operations and 179 standard MCP tools, with 26 in restricted mode. The packaged CLI archive included the intelligence engine and local CLIP adapter.
