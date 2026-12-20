# Intelligent Shorts

## Generate and review

1. Open a Shorts category. Choose a local recording or an existing project video. Reusing the same asset preserves cached analysis and prior feedback.
2. Choose a template, 1–15 drafts (default 10), and minimum and maximum lengths from 15 to 60 seconds. Set both to the same number for a fixed length. Shorter sources, repeated scenes and incomplete dialogue can reduce the count. Reelio never loops footage to fill the quota.
3. Choose **Auto** for combined picture, dialogue and voice evidence. **Visual-first** favors reveals and sustained motion. **Complete thoughts** prioritizes timed speech, and **Voice reactions** requires a change in vocal delivery. Upload subtitles or select full local transcription when complete dialogue matters. The standard setup works without a speech model.
4. Select **Natural** for a continuous cut, **Balanced** to shorten quiet, still gaps of at least 1.6 seconds, or **Brisk** for a 0.9 second threshold, shorter handles and stronger camera motion. Each cut protects the highlight, motion, detected voice and known subtitle intervals. The configured minimum limits how much footage can be removed.
5. Select a draft to see both previews and the evidence for its score. **Auto** framing prefers the sampled speaker when OpenCV is available, holds through brief dropouts, and falls back to motion or center. Shot changes reset the crop. Custom compositions keep their own layout. Review the crop when speakers overlap, the subject is occluded or the camera moves quickly.
6. For a draft with audio and no captions, choose a cached Whisper model, select **Transcribe this short**, and approve the local task. Inspect the transcript before adding captions. The task covers the draft's source interval, including any internal pauses removed from playback. Only retained words appear during playback. The edit checks the child revision, preserves the existing cuts and clears approval. See [local model setup](media-intelligence.md#local-setup).
7. **Open timeline** gives each short its own undoable project, including source clips, audio, camera keyframes and text. Approve favorites, reject unwanted moments or swap in an alternative. The next generation skips candidates containing the rejected anchor or midpoint. Uncheck **Skip previously rejected moments** to reconsider them.
8. Export one draft directly or use **Select approved** and **Export selected**. A batch uses a fixed revision for each draft. Selecting both orientations queues vertical first, then horizontal. Keep the page open for progress, the second queue and download links. No publishing occurs.

## Ranking and integration

The clipping scanner samples the whole recording in cached one-minute chunks. It compares local motion, scene changes, held reveals, vocal changes and optional timed dialogue. A matching Phase 4 index can contribute additional events from scene, saliency, subject return and speech evidence. Generation does not require a separate index pass.

For each event, the ranker fits the source range around setup and payoff, considers nearby visual cuts, and expands across intersecting dialogue and nearby question–answer pairs. It skips incompatible ranges. The final quality score combines event strength (65%), opening hook (15%), context (12%) and sustained picture activity (8%). The first three sampled seconds and timed question or hook patterns inform the opening score. Visual evidence substitutes for context when timed speech is unavailable. These scores are editorial heuristics. They do not measure viewer retention or predict views.

Selection favors distinct evidence across the recording. It checks sampled picture fingerprints, transcript similarity and source overlap. Replays with different framing or narration can evade these checks. Review lower-confidence picks before exporting.

The editor uses the existing project clipping API. Post the asset ID with `full_transcription: false` to `/highlights/analysis` for scouting. Pass the completed candidate revision, mode, target, `window` with integer `min_seconds` and `max_seconds`, and `skip_rejected` to `/analyses/{job_id}/highlights`. Omitting the window retains legacy ranking. Send selected IDs to the existing production endpoint with the desired style. A completed, approved child workflow with a clip speech artifact can be applied using `PUT /shorts/{short_id}/captions` with its run ID, timeline revision and caption preset.

## Local benchmark

Run from the repository root with the backend environment, FFmpeg with flite, FFprobe and the cached tiny Whisper model. Omit `--speech` to skip speech recognition. The script creates a temporary project, starts a separate local server and removes its fixtures on exit.

```sh
backend/.venv/bin/python scripts/benchmark_shorts.py --speech --exports 15
```

Measured on Linux with an AMD Ryzen 5 5600H. The six-minute 384 × 216, 12 fps synthetic recording contains 15 separate motion events, still intervals and a spoken opening. The run used Auto ranking, a 15–25 second window, Balanced pacing and automatic framing.

| Stage | Wall time (s) | Peak sampled RSS (MiB) |
| --- | ---: | ---: |
| Import | 0.092 | 120.9 |
| Picture and audio analysis | 2.913 | 283.3 |
| Rank | 0.027 | 229.6 |
| Build 15 editable timelines | 0.197 | 230.7 |
| Transcribe and caption first short | 2.203 | 502.7 |
| Preview first short | 2.152 | 402.9 |
| Batch export 15 vertical MP4s | 67.630 | 400.1 |

All 15 expected event centers fell inside separate selected intervals. FFprobe confirmed 720 × 1280 video, audio and duration within 50 ms of each draft. The source timeline stayed at revision zero. Server startup, fixture generation and final file inspection are excluded. Memory is summed resident memory of the local server and its descendants sampled about every 50 ms via Linux procfs. Shared pages can be counted more than once, and short spikes can be missed. These timings describe this fixture and hardware. High-resolution recordings, dense dialogue and device load will change the results.
