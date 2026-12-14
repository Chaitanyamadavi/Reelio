# Phase 11 demonstration results

The fixtures use original synthetic footage, local speech generated with FFmpeg's flite voice and the repository's authorized Fieldnotes browser fixture. The verification script saves MP4 files, representative JPEGs and reports under `artifacts/director-demo/`. The development machine ran the exports in Eco mode.

| Local demonstration | Dimensions | Duration | Frame count at 30 fps |
| --- | ---: | ---: | ---: |
| Reference-guided preview | 640 × 360 | 4.000 s | 120 |
| Revised caption preview | 640 × 360 | 4.000 s | 120 |
| Reference-guided final | 1920 × 1080 | 4.000 s | 120 |
| Podcast short final | 1080 × 1920 | 4.567 s | 137 |
| Website storyboard final | 960 × 540 | 2.400 s | 72 |
| Authenticated Codex CLI final | 640 × 360 | 3.000 s | 90 |

The reference sampler detected a cut at 2.000 s and derived an average shot length of 2.000 s. The edited example used one authored four-second source shot. The comparison report shows that difference, along with sampled palettes and RMS. The reference video did not become part of the edited timeline.

An approved stage applied the reference profile and saved an inspected preview. Structured feedback reduced the captions from 42 to 34 while preserving intervals 0.350–2.250 s and 2.400–3.850 s. The podcast workflow generated two editable child projects and previewed and exported the first. Its verified captions occupied 0–1.975 s and 1.975–4.555 s. The website storyboard used a user-approved local screenshot, editable template animation, the authored brand and an original music bed and effect.

Representative frames showed the expected synthetic colour chart, readable podcast captions and the Fieldnotes workspace with branded headings. The exported streams in the three production demos started together and had matching stream durations within one frame. The sampled checks found no near-black frames or near-full-scale PCM values. Fixture source hashes matched before and after processing. The stream check measures container timing. Creative quality and source-level lip sync remain human review tasks.

## Local performance measurements

| Measurement | Result |
| --- | ---: |
| Four-second reference analysis | 0.186 s |
| Cached reference lookup via MCP | 0.044 s |
| Profile creation via MCP | 0.045 s |
| Atomic edit stages in the reference workflow | 0.006 s each |
| Reference workflow with preview, revision and final export | 20.49 s |
| Podcast workflow with preview and final export | 7.56 s |
| Website approval, screenshot and final render | 23.75 s |
| Compact context for two assets | 987 UTF-8 bytes |
| Scripted reference workflow | 20 MCP calls |

The equivalent-edit microbenchmark used three cuts, an aspect change and one grade. Individual calls took 0.35 s across five MCP calls and five timeline commits. The Director run took 1.52 s across five MCP calls and one timeline commit, including session creation, validation, dry run and status. The committed edit stage itself took 0.005 s. Both runs produced equivalent clip timing, aspect and grade. These are single-run timings that include client and runtime overhead.

## External clients

The Python MCP SDK demo initialized stdio, discovered typed tools, executed the reference plan, continued after an explicit approval, inspected the comparison and submitted a revision. The client disconnected during the final encode and reconnected to finalize the session.

A separately authenticated Codex CLI run created a synthetic session, saved and dry-ran a plan, executed its edit and export, read the quality report and finalized the session. That run used 13 MCP calls including validation retries. Its 640 × 360 output was verified independently. A prior full-HD Codex attempt reached the existing memory guard before export. The successful integration run used the smaller explicit fixture and a per-launch allowlist for the authorized synthetic test. No personal media or images were sent. Claude Code was unavailable on the machine.

## Reference-paced recipes

Reference analysis reports the median of complete shot intervals when the sample contains at least two. The derived profile uses that duration for guidance and retains support for cached analyses written before the field was added. If a sufficiently long attached transcript contains enough speech, the profile suggests short caption groups for faster delivery and longer groups for slower delivery. The suggestion uses speaking rate and can be edited. A reference-guided recipe adjusts source windows to use the requested runtime when the available source footage permits it, while retaining required and excluded range handling.

The [generated source reference](demos/study-reference.mp4) measured 0.333, 0.667, 0.667 and 2.333 s shot intervals at three picture samples per second. Reelio measured a 1.000 s mean and a 0.667 s complete-shot median. The [generated final export](demos/reference-guided-final.mp4) passed through a saved plan, dry run, per-stage approvals for the fixture, preview, caption revision, and final export. FFprobe measured four seconds at 1920 × 1080 and 30 fps with 120 frames. Both inputs matched their original SHA-256 hashes. The quality report measured audio and sampled pictures for black frames and caption placement.

```sh
REELIO_NODE="$(command -v node)" uv run --directory backend --locked python -m reelio_director.demo style --output /tmp/reelio-reference-demo
```
