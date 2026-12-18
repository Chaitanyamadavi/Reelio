# Reelio working prototype · 0.15.1

Verified on 14 December 2026 with the local npm package on Linux x64. [Watch the two-second Reelio export](prototype/gold-horizon.mp4) or inspect the [editor](prototype/editor.png), [trim controls](prototype/trim.png) and [template gallery](prototype/gallery.png) at 1366 × 768.

![Reelio showing the refined Gold Horizon preview and finished download](prototype/editor.png)

## Run locally

Use Node 22.13+ within 22.x, 24.x or 26+, npm, Python 3.12, uv, Chrome or Chromium, and FFmpeg with FFprobe, the fd protocol, libx264, AAC and libass. See [installation and optional engines](install.md). From the repository root, build and launch the local package.

```sh
npm ci
npm run pack:cli
npm exec --ignore-scripts --package ./artifacts/cli-distribution/reelio-0.15.3.tgz -- reelio
```

Review the initial dependency prompt. The launcher opens the browser on loopback. If an earlier version is running, stop it before switching runtimes. For source development, run `npm ci`, `uv sync --project backend --locked` and `npm run dev`, then open [the local editor](http://127.0.0.1:5173). The source and packaged runtimes have separate project directories by default.

- **AI edit** — Sign in to an installed Codex or Claude Code client. Choose **Start with your agent**, add source footage, and optionally select a separate reference. Authorize the project details, review the proposed cuts, then choose **Approve edit**. Check the rendered preview and request changes as needed. **Approve and export** is a separate decision. Authorized instructions and numerical editing traits go to the agent. Source media and renders stay local.
- **Manual edit** — Choose **Open Editor** and **Import media**. The first video imported into a new project starts its timeline. Use **Add clips manually** for more clips or an existing empty canvas. Select a timeline clip, adjust its source times and choose **Trim**. Use the header **Export** button to render a preview or an MP4. Older renders carry a revision label. Manual edits stay in the local timeline history.
- **Templates** — Open **Intelligent clipping** and expand **Short-form templates**. All 13 presets include locally rendered Fold Lamp examples in the editor. Generate Shorts has its own category templates. The six homepage skills also work without videos. The [media registry instructions](short-form-examples.md#gallery-media) explain how to credit future references and distinguish them from Reelio renders.

## Verification and scope

| Area | Checks performed |
| --- | --- |
| Project storage and imports | Created projects, imported MP4 and WebM, reopened a project by URL, checked byte ranges, integrity, history and cache invalidation. Unchanged projects reuse immutable summaries during discovery. |
| Agent, Director and MCP | Authenticated Codex proposed cuts for real moving footage. Checked revision zero before approval, separate edit and export approvals, a title refinement, cancellation and revision two. The download remained available on reload after finalizing the session. The installed Director-only bridge checked health, listed the scoped project, opened a session and denied an unrelated project. |
| Timeline and effects | Exercised playback, trim, undo, redo and preview in Chrome. Regression suites cover cuts, captions, motion, audio, camera, visual effects, scenes, capture, speech, clipping and the renderer. Some tests use fixtures or mocked clients. |
| Gallery and layout | Checked search, selection and clearing filters with all 13 templates and no demo players. Verified viewport and panel widths at 1366 × 768. Reopened the AI result at 390 × 844. |
| Packaging and recovery | Tested core setup, offline upgrade from 0.15.0, a resumed upload after interruption, port conflicts, checksum and schema rejection, rollback and reinstall on disposable data. Verified unchanged hashes for the project manifest, media and export. |

### Render checks

These are actual Reelio outputs. The reference used in the AI test was a locally color-shifted excerpt and is excluded from the gallery. The title test used [NASA orbital footage](https://commons.wikimedia.org/wiki/File:Earth_Illuminated-_ISS_Time-lapse_Photography.webm) with a generated chord replacing the source soundtrack. The manual test used [Akum20’s CC0 farm footage](https://commons.wikimedia.org/wiki/File:Image_of_birds_chirping_in_a_farm.webm) with its own sound. [Source inventory](dependency-inventory.md)

| Output | Resolution | Duration | Frames |
| --- | --- | ---: | ---: |
| Gold Horizon, refined from First Light | 1920 × 1080 | 2 s | 60 |
| Manual trim, Eco preview | 640 × 360 | 12 s | 360 |
| Manual trim, final MP4 | 1920 × 1080 | 12 s | 360 |

FFprobe measured H.264 at 30 fps and AAC starting at zero, with matching audio and video duration for these files. FFmpeg decoded both streams in full. For Gold Horizon, Director measured zero clipped audio samples and a peak of −10.25 dBFS. None of eight sampled frames was black. Creative quality still needs human review. The two-second test source is 720p, so the 1080p output is upscaled. The manual source is 1080p.

### Performance and limitations

The test host had a Ryzen 5 5600H, GTX 1650 and 5.6 GiB of RAM visible to Linux. Use **Eco** first. The editor reduces idle project and agent polling, skips background refreshes for hidden tabs and caps Eco playback updates at 30 per second. Rendering uses a project snapshot and the existing single heavy-job slot. Edits can continue during export. Starting another heavy job can require waiting, and low memory can still stop a render.

Across two installed-package runs, the 12-second preview took 4.88–4.98 s and the export took 14.48–14.52 s. Undo followed by redo took 129–141 ms while export was active. These timings include browser polling and are a small sample. A separate one-second FFmpeg NVENC encode passed on the GTX 1650. The measured end-to-end runs used Eco software encoding.

- Only Codex was exercised live. Agent editing needs sign-in, connectivity and available quota. Manual work can run offline after setup.
- Live timeline playback approximates the composition. Use a rendered preview to judge effects and the full audio mix. The manual test exercised a single primary video and source audio.
- Optional model downloads, long-form stress tests, every advanced control, every hardware profile and other operating systems were outside this run. The core package needs optional dependencies for speech, masks, tracking, capture and Remotion. See the [release constraints](install.md#licensing-and-public-distribution).
- Imported media identities include filesystem metadata. Moving a copied project to another directory can cause an integrity warning even with identical file contents. Use the original project directory for in-place upgrades.

### Reproduce the checks

The Linux run passed 194 backend tests, 29 frontend tests, 9 renderer tests and 10 CLI tests. The production build and lint checks passed. The tarball measured 642,921 bytes, down from 8,478,980 bytes for 0.15.0.

Run `npm run lint`, `npm run build` and `npm test`. On memory-constrained machines run the suites serially with `npm run test:cli`, `npm run test --workspace @reelio/frontend -- --maxWorkers=1`, `npm run test --workspace @reelio/renderer -- --maxWorkers=1` and `uv run --directory backend --locked python -m pytest`.

Use an isolated Reelio home and a running loopback URL for the browser checks. Install the test dependencies with `uv sync --project backend --locked --all-extras`. Set `ORIGIN` to the server URL without a trailing slash and `CHROME` to its browser executable path. The manual fixture should be a landscape video with audio lasting at least 13 seconds. The AI script runs automated approvals on its own test project and consumes authenticated Codex usage. Supply only authorized test material.

```sh
backend/.venv/bin/python scripts/verify_prototype.py "$ORIGIN" "$CHROME" artifacts/check/manual /path/to/birds.webm
backend/.venv/bin/python scripts/verify_automation_experience.py "$ORIGIN" "$CHROME" artifacts/check/ai --footage /path/to/earth.webm --footage-start 105
```

The scripts save screenshots, rendered files and verification JSON in the selected output directories. The local package, generated test projects and full manual renders are excluded from Git.
