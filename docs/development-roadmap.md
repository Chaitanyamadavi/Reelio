# Reelio development roadmap

Reelio uses signed-in Codex and Claude Code clients for natural-language direction. FastAPI owns revisions and history, and the seven editing engines run locally. Keep manual controls available in the editor, with automation as the primary path. Preserve the white visual direction and keep the interface original.

The starting point is Phase 14 at `44069f1`, with 186 reported tests. Keep each feature branch independently reviewable and record measured results, platform coverage, and remaining limitations as milestones ship.

| Order | Milestone | Acceptance |
| --- | --- | --- |
| 1 | Runtime upgrades | A newer trusted npm launcher can stage and select its runtime on the next stopped launch. Verify cache-only setup, rollback, and preservation of project files. |
| 2 | Short-form style research | Record dated Instagram Reels and YouTube Shorts evidence, source limitations, and traits that can be expressed through Reelio’s engines. |
| 3 | Template library | Review PR #15. Render and inspect the five presets, expose them in the editing workflow, and expand the library with reproducible, play-ready original footage. |
| 4 | Beat synchronization | Analyze local music, choose supported cut boundaries near measured onsets, and retain unsynchronized editing when the source has weak or irregular rhythm. |
| 5 | B-roll placement | Select from authorized assets using scene and transcript evidence. Preserve speech continuity and let users inspect the proposed placements. |
| 6 | Reference analysis | Measure pacing, framing, captions, color, and rhythmic alignment. Record where the analysis comes from and map traits onto the project’s own media. |
| 7 | Cinematic controls | Expand reusable typography, transitions, motion graphics, and grading with verified renders. |
| 8 | Clipping and storytelling | Improve candidate selection, opening hooks, and contextual completeness for speech and process footage. |
| 9 | Audio and sound design | Improve dialogue, loudness, ducking, and placement of original or licensed sounds. |
| 10 | Security | Audit local API, web capture, media processing, subprocesses, authentication boundaries, and dependencies. Add defensive regression coverage. |
| 11 | Performance | Measure CPU, GPU, memory, render times, and quality on representative fixtures before and after changes. |
| 12 | Installation and onboarding | Verify packaging and project setup on Linux, macOS, and Windows. Verify both authenticated client paths. |
| 13 | End-to-end quality | Exercise brief through export with interrupted work, offline media, and tests for each of the seven engines. |
| 14 | Further capabilities | Prioritize gaps found in production workflows and quality measurements. |

## Progress on 13 December 2026

- The foundation includes the five playable short-form templates from [PR #15](https://github.com/Chaitanyamadavi/Reelio/pull/15).
- Runtime upgrades and onboarding are in [PR #16](https://github.com/Chaitanyamadavi/Reelio/pull/16) and [PR #24](https://github.com/Chaitanyamadavi/Reelio/pull/24). The latter is stacked on the runtime upgrade.
- Beat sync and transcript-guided B-roll are in [PR #17](https://github.com/Chaitanyamadavi/Reelio/pull/17) and [PR #18](https://github.com/Chaitanyamadavi/Reelio/pull/18). The latter is stacked on beat sync. Both include measured MP4s.
- Reference pacing, cinematic tools, and context-aware clipping are in [PR #19](https://github.com/Chaitanyamadavi/Reelio/pull/19), [PR #20](https://github.com/Chaitanyamadavi/Reelio/pull/20), and [PR #21](https://github.com/Chaitanyamadavi/Reelio/pull/21). Each includes an original rendered example.
- Editor browser policy, audio improvements, and measured PCM analysis speedups are in [PR #22](https://github.com/Chaitanyamadavi/Reelio/pull/22), [PR #23](https://github.com/Chaitanyamadavi/Reelio/pull/23), and [PR #25](https://github.com/Chaitanyamadavi/Reelio/pull/25).
- [PR #26](https://github.com/Chaitanyamadavi/Reelio/pull/26) adds local demonstrations and filters for all 13 clipping styles. Title cards fit their available space in the program monitor and exported picture.

The combined checkout through PR #29 passed 238 tests on Linux x64. This included 193 backend, 26 web, 9 renderer, and 10 CLI tests. The offline npm package installed 32 locked Python dependencies from a seeded cache. A Chrome run played each gallery video, confirmed one active player, checked the gallery width at 390 px and recorded zero content policy violations. A generated two-second project produced a 640 × 360 preview and a 1920 × 1080 export. Both fully decoded with 60 H.264 frames at 30 fps and AAC sound. The scoped MCP bridge exposed 26 tools and denied a request outside its project. Codex reported a signed-in account. Claude Code was absent on the test host.

[PR #27](https://github.com/Chaitanyamadavi/Reelio/pull/27) removes the second encode for eligible captioned videos. On a six-second 1080p synthetic timeline, median elapsed time fell by 40% with libx264 and 45% with NVENC. Peak child RSS fell by 12.5 MiB and 13.3 MiB respectively. The result retained more detail against a direct filter reference and produced larger files. These measurements cover one workload.

[PR #28](https://github.com/Chaitanyamadavi/Reelio/pull/28) adds a local shot list before edit approval and protects manually changed cuts. A live signed-in Codex workflow on synthetic media displayed the proposed source interval at revision zero, applied a title change and exported at revision two. Cancelling the next request kept the completed revision.

[PR #29](https://github.com/Chaitanyamadavi/Reelio/pull/29) corrects red-only cut analysis and distributes the browser planner’s eight-second sample over the opening, middle and end of long recordings. A generated green and blue recording yielded the expected absolute shot boundaries at 2, 8 and 15 seconds.

The [template comparison in PR #26](https://github.com/Chaitanyamadavi/Reelio/blob/feat/complete-template-gallery/docs/demos/short-form-comparison.mp4) combines three seconds from each of the 13 original style renders. The 39-second file fully decoded with 936 frames at 24 fps, 960 × 540 and AAC. One frame from each section was visually inspected.

The remaining validation backlog includes native macOS and Windows installs, the live Claude Code workflow, broader dependency and capture auditing, and performance measurements for multi-layer and long-form renders. The short-form library can expand through the same reproducible fixture and export workflow.

## Short-form research on 13 December 2026

| Observed treatment | Reelio application |
| --- | --- |
| Instagram trend roundups document audio-timed reveals, quick-cut personal recaps, and behind-the-scenes process footage. Treat these examples as a dated editorial sample. [Later’s Reels roundup](https://later.com/blog/instagram-reels-trends/) · [NapoleonCat’s December roundup](https://napoleoncat.com/blog/instagram-reels-trends/) | Use a single reveal for a product edit, keep process shots in a readable order, and give montage cuts an explicit musical cue. |
| Meta’s Edits app supports animated text and captions, clip transitions, and keyframes. These features show what the platform gives creators control over. [Meta’s Edits announcement](https://about.fb.com/news/2025/04/introducing-edits-streamlined-video-creation-app/) | Offer a readable quiet caption treatment and a separate word-highlight treatment. Keep both within vertical safe areas. |
| YouTube supports snapping, timed text, beat sync, and editable templates. OpusClip’s vendor dataset reports frequent caption animation among the Shorts examples it analyzes. That dataset reflects the vendor’s clips and cannot establish a causal effect on reach. [YouTube’s Shorts publishing tools](https://blog.youtube/news-and-events/new-creation-tools-youtube-shorts-2025/) · [OpusClip’s Shorts analysis](https://www.opus.pro/research/how-to-go-viral-youtube-shorts) | Pair a speech-first template with a beat-driven montage. Keep captions legible, and verify cut timing against the rendered audio. |

Use generated or explicitly licensed footage, audio, and text for demonstrations. Record the source treatment and measured output alongside each demo.
