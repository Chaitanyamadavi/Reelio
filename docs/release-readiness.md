# Reelio Phase 12 release readiness

**Local workstation use was verified on the test host. Public distribution remains blocked pending the items below.**

Phase 12 hardens the existing seven engines, Intelligent Clipping, Director and browser editor. It retains the local FastAPI and shared timeline architecture. See the [prioritized audit and safe regression procedures](production-audit.md), [dependency and asset inventory](dependency-inventory.md) and [agent trust model](agent-onboarding.md).

## Subsystem status

| Subsystem | Status | Evidence and remaining work |
| --- | --- | --- |
| Cut, Typography, Motion, Audio, Camera, Visual and Scene engines | Verified | Engine regressions and one 66-second full-HD combined production export. Optional person segmentation and camera tracking have separate synthetic regressions. |
| Project persistence, timeline undo/redo and Director receipts | Verified | Existing manifests load. Tests cover concurrent writer rejection, failed writes, corrupt manifests, missing or changed media, resumable uploads and atomic Director receipt recovery. Physical power-loss recovery testing remains outstanding. |
| Local browser boundary and stdio MCP | Verified | Host, Origin, Fetch Metadata and body limits tested with local fixtures. The scoped launcher rejects unrelated projects and direct editing. Agent-authored plans paused at required checkpoints. |
| Intelligent Clipping and Whisper CPU | Verified | 10-, 30- and 60-minute real narration runs completed import, persisted speech analysis, ranking, short creation, preview and batch export. Interrupted speech resumed from a checkpoint. |
| Browser capture | Partially verified | Target, redirect, DNS, permissions and fresh-context behavior tested with controlled fixtures. Broad compatibility on sites with third-party assets and non-Linux sandbox verification remain open. |
| Local rendering, cache reuse and resource policy | Verified | Eco production runs, equivalent frame hashes for static-frame optimization and a measured capture comparison. The GTX 1650 driver and NVENC were unavailable on this host. |
| External agent | Partially verified | Authenticated Codex CLI completed project discovery, brief, context, plan, dry run, preview, revision, final approval and final export. Claude Code remains unverified because its executable was unavailable. |
| Native multi-user isolation, shared remote hosting, desktop packaging | Unsupported | Loopback native programs share the local OS user boundary. The app is documented for a local workstation. |
| Licensing and distributable binaries | Release-blocking | Decide Remotion eligibility and reporting for the intended distribution. Audit FFmpeg builds and codec obligations, browser redistribution and the exact model-weight and bundled dependency notices. |
| Platform matrix | Partially verified | Verified on the Linux development host. macOS and Windows browser capture, writer exclusion, shutdown and production rendering remain unverified. |

## Authorized production results

Local artifacts live under `artifacts/hardening/`. The files are intentionally excluded from Git. The evidence uses actual human narration from LibriVox and licensed moving imagery from NASA and Akum20, plus the original Fieldnotes fixture. Source checks verified imported data and hard-linked short bytes after processing. [Fixture attribution](dependency-inventory.md)

| Production output | Dimensions | Frames at 30 fps | Duration |
| --- | ---: | ---: | ---: |
| Podcast short A, actual LibriVox narration | 1080 × 1920 | 1,031 | 34.367 s |
| Podcast short B, same verified batch | 1080 × 1920 | 1,006 | 33.533 s |
| Reference-guided documentary with all seven engines | 1920 × 1080 | 1,980 | 66.000 s |
| Approved Fieldnotes product video, three editable scenes | 960 × 540 | 216 | 7.200 s |
| Codex-refined documentary and local final export | 1920 × 1080 | 1,980 | 66.000 s |

Frame counts and clocks were checked on encoded MP4 streams. The measured audio start offsets were zero. The full-HD landscape's 13 resolved caption intervals were checked against the authored timeline and against representative rendered frames. The landscape inspector flagged 18 sampled near-black frames across dark orbital passages. Representative frames showed active, intended night imagery, and a whole-video FFmpeg scan at a 2% black level and 99.5% image coverage reported zero intervals lasting 0.1 seconds. The website output showed the approved capture and the three authored scenes in order. Editorial quality and source-level lip sync require human review.

The real Codex test used three operator approvals between two plan versions. A resume without consent remained at its checkpoint. Direct mint attempts using the MCP client identity were rejected. The authenticated CLI made 23 tool calls, including validation retries. Context result sizes in its trace were approximately 2.2–3.3 KiB in the CLI wrapper. The verified client used a project scope and a restricted client allowlist. The server-side Director-only discovery and execution restrictions have separate regressions. No personal footage or preview images were sent.

## Long-form speech

Speech used the cached tiny model with CPU inference and genuine narration. The 60-minute source comprised contiguous chapters. There was no repeated short audio loop. End-to-end completion includes ranked candidates, an editable child, preview and batch export for each length. The first one-hour preview hit the RAM guard, and retry reused the complete persisted speech analysis.

| Source | Committed chunks | Active analysis | Speech inference | Source length ÷ inference time | Analysis DB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 min | 10 | 35.8 s | 33.8 s | 17.7× | 456 KiB |
| 30 min | 30 | 88.0 s | 83.6 s | 21.5× | 1.17 MiB |
| 60 min | 60 | 195.4 s | 186.2 s | 19.3× | 2.28 MiB |

In the hardened 10-minute rerun, cancellation followed the first saved chunk at 4.53 s. Resuming reused that chunk, queued in 0.004 s and completed all ten chunks without redoing the saved work. The 30-minute analysis averaged 225% of one CPU core and peaked at 411.5 MiB process-tree RSS. The 60-minute analysis averaged 223% and peaked at 415.1 MiB. The 60-minute source occupied about 110 MiB as mono PCM. An exact repeated request reused the stored analysis in roughly 0.01 s. The refreshed full-HD portrait batch also hit the RAM guard while the regression suite was running. Retrying that same batch by ID with the suite stopped completed both exports in 110.3 s. Representative frames confirmed the fitted artwork titles and captions. The initial attempts, retries and timings are retained separately in the local verification logs.

## Equivalent before-and-after benchmarks

| Workload | Before | After | Observation |
| --- | --- | --- | --- |
| Same 34-second Eco speech preview | 85.85 s, 682.3 MiB peak RSS | 18.61 s, 741.5 MiB peak RSS | The frames matched exactly after decoding. Static artwork saved time and repeated image writes. Peak RSS increased in this sample. |
| Same approved screenshot and silent interaction recording | 4.89 s, 1,231.3 MiB peak RSS | 4.33 s, 1,176.1 MiB peak RSS | Both versions exported 48 frames at 960 × 600 and 15 fps. Chromium and the recording encoder no longer overlap. |

The combined seven-engine landscape job took 118.5 s and peaked at 748.1 MiB RSS. Website capture took 1.5 s, followed by 31.4 s for the three-scene render and inspection. These are single-host timings. CPU values are relative to one core. Process-tree RSS includes shared mapped pages, so it is larger than unique physical allocation.

## Hardware and release gates

Verified hardware was a Ryzen 5 5600H with 12 logical CPUs and about 5.6 GiB presented to Linux. The NVIDIA driver was unavailable. Eco, Balanced and Performance each passed a small H.264 export at the requested 320 × 180 and 30 fps. The Performance smoke reached the encoder availability check and completed in software. Software encoding carried the longer production runs. Configure NVENC and repeat realistic exports before promising acceleration. Source installs require the locked Python 3.12+ and Node version, FFmpeg and FFprobe with `fd`, H.264/AAC and libass, and a working sandboxed Chromium-based browser for capture. Optional speech, camera and segmentation functions need their corresponding extras and local models.

Release blockers are Remotion and binary/asset redistribution clearance, the Linux-only validated writer and browser environment, independent hostile-browser and cross-platform testing, and a supported local deployment and backup story. Raw native REST remains a same-user interface. Keep it loopback-only and constrain external agents to the scoped stdio surface when delegating production.

## Testing and reproduction

The final verification passed 149 backend tests, 19 frontend tests and six renderer tests, plus Ruff and ESLint, formatting checks, TypeScript and both production builds. The repository's backend tests and Node workspace tests exercise the existing engines, security boundaries, request and upload limits, corrupted manifests, interrupted writes, local browser isolation and approvals. The verification scripts use local paths and the installed locked environment. Keep test recordings and generated MP4s in the ignored artifact directory. See `scripts/verify_longform.py`, `scripts/verify_production.py`, `scripts/verify_capture_performance.py` and `scripts/verify_codex_workflow.py`.
