# Phase 0 baseline test report

**19 December 2026 · Linux x86-64 · `integration/working-prototype` at `a8b1639` · CLI 0.15.3**

**296 tests passed with zero failures and zero skips.** Both builds and both browser workflows passed. No critical product defect required a runtime change. Phase 0 adds documentation and a repeatable offline verification script. The most important known limitation is that a server restart loses ordinary export lookup even when the MP4 still exists.

[Module map](current-architecture.md) · [Debt register](technical-debt.md) · [Proposed architecture](proposed-architecture.md) · [Roadmap](architecture-roadmap.md)

## Environment and scope

- AMD Ryzen 5 5600H, 6 cores and 12 logical CPUs. Linux reported 5,769 MiB RAM. NVIDIA GeForce GTX 1650, 4,096 MiB VRAM, driver 595.84. Baselines use this one workstation with normal background load.
- Node 22.23.4, npm 10.9.9, CPython 3.12.3, uv 0.13.12, FFmpeg and FFprobe 6.1.1, Google Chrome 158.0.8127.36. The source environment had the capture, speech, camera and visual extras. The isolated CLI installation used the core profile.
- Audited the 307 tracked files at the starting revision. Local projects, secrets, generated artifacts, caches and dependency trees were outside the source inventory. Tests used disposable project roots and generated media. No private upload, live signed-in agent request or model download was performed.

## Build, test and registration results

| Check | Result | Scope |
| --- | --- | --- |
| Git hygiene | Pass | Clean initial status, no unmerged index entries or conflict markers |
| Dependencies and build | Pass | uv locked resolution, npm workspace inventory, production Vite build, both TypeScript projects and Node syntax checks |
| Static checks | Pass | ESLint in both workspaces, backend Ruff lint and format, extra TypeScript unused locals and parameters, Python compilation and a scan of local imports |
| CLI | 10 passed | Argument validation, runtime selection, installation state, configuration, lease and service identity |
| Frontend | 39 passed in 15 files | Vitest with jsdom, one worker, 25.57 s |
| Renderer | 9 passed in 2 files | Motion evaluation and title fitting, one worker, 0.254 s |
| Backend | 238 passed in 28 test modules | Pytest including subprocess, media, browser and MCP integration, 101.48 s |
| Architecture verification | Pass | 97 Python package files imported. 164 method/path pairs across 147 OpenAPI paths. No duplicate declarations in the checked routers. |
| CLI package | Pass | 6,840,962-byte tarball, 148 entries. Isolated offline npm installation and 33 locked core Python packages. Service started, stopped, restarted and stopped cleanly. |

The suite components ran separately to limit memory pressure. The first CLI run had three `listen EPERM` failures in a restricted environment. All ten passed with loopback available. The default uv cache lacked the Linux NumPy wheel. Seeding the temporary CLI cache from an existing Linux build allowed offline setup. The sandbox exposed no GPU. The host passed an actual one-frame NVENC encode before benchmarking. No test expectations or runtime limits were relaxed.

### Editing engines and MCP

| Surface | Evidence from this run |
| --- | --- |
| Cut | `test_cut`, `test_cut_api`, `test_store`, `test_export` cover atomic batches, history, revision conflicts, trimming, gaps, unsupported tracks and media. |
| Typography | `test_typography` and `test_transcription_api` cover linked timings, correction, ASS and captioned frames. The Shorts run used cached tiny Whisper weights. |
| Motion | `test_motion` ran the combined local browser/FFmpeg render with timing and audio checks in 15.63 s. This is test wall time. |
| Audio | `test_audio` checks PCM analysis, fades, loop phase, ducking, limiting and mixed output. |
| Camera | `test_camera` checks source-clock transforms, tracking behavior, cancellation and a rendered portrait crop. |
| Visual | `test_visual` covers grade, effects, mask cache, fallback, depth and audio alignment. Some inference paths use test doubles. |
| Scene | `test_scene` exercises scene edits, ordering, transition and audio export. The empty-canvas integration test took 11.96 s. `test_capture` uses a controlled Playwright fixture. |
| MCP and Director | 171 unique standard tools, 26 in Director-only mode. Validated 171 input and 170 output schemas against JSON Schema Draft 2020-12. `request_preview_frames` returns image content. The stdio suite checks exact discovery, strict arguments, file scope, shared history, approval grants, clipping and reconnect during export. |

A static count found 55 distinct literal tool names in the success and expected-error helpers in `test_mcp.py`. Discovery and schema validation cover the whole catalog. Behavioral coverage is selective. The packaged bridge separately checked health, scoped listing, Director session creation, project context and denial of another project.

### Browser and restart checks

1. The installed editor created a project, imported a Unicode-named MP4, added a clip at revision 1, rendered an Eco preview and exported the final video. Byte-range reads and integrity checks passed. FFprobe measured both outputs at 60 H.264 frames, 30 fps, 2.000 s, with AAC. FFmpeg decoded both streams in full.
2. The source app's `verify_shorts.py --formats` generated a 16 s 1080p speech and flash fixture. Analysis took 3.327 s in the API log. Chrome exercised synchronized 360×640 and 640×360 previews, mobile seek, saved framing, caption placement and original, vertical and horizontal downloads. All three exports played at 1920×1080, 720×1280 and 1280×720 respectively. The test compared decoded audio and frame counts. Flash and tone onsets matched 6.4 s and 9.4 s on both previews and all three exports. These are two sync samples. Metadata and thumbnails saved, upload was dismissed, and the corrected 15.8 s cut reopened with both previews reused.
3. After restarting the temporary CLI service, the snapshot still reported revision 1, integrity passed for one asset and both MP4 files were on disk. `GET /api/projects/{id}/exports` returned 404. See D3 in the [debt register](technical-debt.md).

| Two-second Eco fixture | Resolution | API job time | Browser check time |
| --- | --- | ---: | ---: |
| Preview | 640×360 | 0.325 s | 0.99 s |
| Final | 1920×1080 | 1.318 s | 2.11 s |

One run each. API times come from job completion logs. Browser check times include clicking the command, polling, retrieval, probing and full decode.

## Resource and rendering baseline

The restarted CLI supervisor and API together averaged **0.30% of one logical CPU** and peaked at **136.2 MiB summed RSS** with no browser connected. Sampled Linux process CPU ticks and resident pages every 100 ms for 10.04 s. Shared pages can count twice.

`scripts/benchmark_captions.py` generates moving 720p test footage and a 48 kHz tone, trims 0.5–6.5 s and applies three captions. It times planning and rendering in Performance mode. The fixture generation and post-render checks are outside that wall time. Three alternating software/hardware pairs used fresh output names.

| Encoder | Wall times in run order (s) | Median wall | Throughput | Median child CPU | Median peak child RSS | Highest sampled GPU / encoder | Peak device VRAM |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| libx264 | 1.486, 1.507, 1.500 | 1.500 s | 120.0 fps | 5.402 CPU-s | 255.0 MiB | 0% / 0% | 5 MiB |
| h264_nvenc | 1.436, 1.377, 1.281 | 1.377 s | 130.7 fps | 1.602 CPU-s | 235.8 MiB | 11% / 38% | 114 MiB |

- Throughput is 180 frames divided by median wall time. Child user plus system CPU comes from Linux `getrusage`. Peak RSS is the child high-water mark reported by the benchmark, excluding the parent Python process. GPU samples are device-wide `nvidia-smi` readings requested every 100 ms across each complete benchmark invocation. Sampling can miss peaks.
- Each output measured 1920×1080, 180 frames at 30 fps, 6.000 s and H.264/AAC. Decoded PCM hashes matched across all six runs. Mean all-frame SSIM against the direct scale and subtitle reference was 0.995317 for libx264 and 0.998744 for NVENC.
- NVENC reduced median wall time by 8.2% and child CPU time by about 70% on this fixture. It produced 11,102,551 bytes versus 4,315,471 bytes for libx264. The encoder settings differ. These measurements cannot predict long-form, multi-layer, concurrent or interactive playback performance.

## Reproduction

From the repository root, use the [installation prerequisites](install.md), locked workspace dependencies, and the existing backend virtual environment with development tools and optional extras. Chrome and local sockets are required for full integration coverage.

```sh
git ls-files -u
git grep -nE '^((<<<<<<<|>>>>>>>|[|]{7})( |$)|=======$)' -- .
uv lock --check --offline --directory backend
npm ls --workspaces --depth=0
npm run build
npm run lint --workspace @reelio/frontend
npm run lint --workspace @reelio/renderer
for workspace in frontend renderer; do
  node_modules/.bin/tsc -p "$workspace" --noEmit --noUnusedLocals --noUnusedParameters
done
npm run test:cli
npm run test --workspace @reelio/frontend -- --maxWorkers=1
npm run test --workspace @reelio/renderer -- --maxWorkers=1
(cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check .)
(cd backend && .venv/bin/python -m pytest -q -ra --durations=10)
PYTHONPATH=backend backend/.venv/bin/python scripts/verify_architecture.py
```

The marker search should return no matches. The offline verifier imports the source packages, compares declared routes with OpenAPI and inspects MCP schemas without starting a server. Run the following on Linux with working NVENC. For CPU-only hosts omit the hardware invocation and report GPU measures as unavailable.

```sh
out=$(mktemp -d)
export PYTHONPATH="$PWD/backend"
for run in 1 2 3; do
  backend/.venv/bin/python scripts/benchmark_captions.py "$out/cpu-$run.mp4"
  backend/.venv/bin/python scripts/benchmark_captions.py "$out/gpu-$run.mp4" --nvenc
done
```

In a separate terminal, sample with `nvidia-smi --query-gpu=timestamp,utilization.gpu,utilization.encoder,memory.used --format=csv,noheader,nounits -lms 100`. Stop sampling after the last run.

For packaged verification use `npm run pack:cli -- "$out"`, install the local tarball into an isolated prefix, set a fresh private `REELIO_HOME` and follow [offline setup](install.md) with a populated Linux wheel cache. Start the test service on port 0. Use its loopback origin without the editor hash. The second command below targets a separate source service with a disposable `REELIO_PROJECTS_DIR`, compiled frontend, cached tiny speech model and FFmpeg with flite.

```sh
backend/.venv/bin/python scripts/verify_cli_install.py "$origin" "$(command -v google-chrome)" "$out/cli" \
  --bridge "$REELIO_HOME/mcp-bridge.mjs" --node "$(command -v node)"
backend/.venv/bin/python scripts/verify_shorts.py --origin "$source_origin" --output "$out/shorts" --formats
```

No cross-platform, live provider, long-form endurance or subjective quality certification is implied. Earlier [release results](release-readiness.md) and [CLI measurements](cli-verification.md) cover different builds.
