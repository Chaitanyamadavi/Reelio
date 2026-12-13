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

## Short-form research on 13 December 2026

| Observed treatment | Reelio application |
| --- | --- |
| Instagram trend roundups document audio-timed reveals, quick-cut personal recaps, and behind-the-scenes process footage. Treat these examples as a dated editorial sample. [Later’s Reels roundup](https://later.com/blog/instagram-reels-trends/) · [NapoleonCat’s December roundup](https://napoleoncat.com/blog/instagram-reels-trends/) | Use a single reveal for a product edit, keep process shots in a readable order, and give montage cuts an explicit musical cue. |
| Meta’s Edits app supports animated text and captions, clip transitions, and keyframes. These features show what the platform gives creators control over. [Meta’s Edits announcement](https://about.fb.com/news/2025/04/introducing-edits-streamlined-video-creation-app/) | Offer a readable quiet caption treatment and a separate word-highlight treatment. Keep both within vertical safe areas. |
| YouTube supports snapping, timed text, beat sync, and editable templates. OpusClip’s vendor dataset reports frequent caption animation among the Shorts examples it analyzes. That dataset reflects the vendor’s clips and cannot establish a causal effect on reach. [YouTube’s Shorts publishing tools](https://blog.youtube/news-and-events/new-creation-tools-youtube-shorts-2025/) · [OpusClip’s Shorts analysis](https://www.opus.pro/research/how-to-go-viral-youtube-shorts) | Pair a speech-first template with a beat-driven montage. Keep captions legible, and verify cut timing against the rendered audio. |

Use generated or explicitly licensed footage, audio, and text for demonstrations. Record the source treatment and measured output alongside each demo.
