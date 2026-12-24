# Browser-led editing

## Generate Shorts

`reelio` opens the homepage. Choose a category, upload a video, pick a template and click **Generate Shorts** to run the [local workflow](../README.md#generate-shorts). The browser imports a single video in resumable chunks. The clipping service analyzes the entire source, including the last partial minute. Stored samples are scoped to the project and source fingerprint. An updated timed transcript can reuse the picture and audio samples.

On each generated short, use the **Start** and **End** buttons above the preview. **+1s** at Start includes one second of earlier source footage. **+1s** at End includes the next second. **−1s** removes one second from the chosen edge. Each click saves the change and returns the short to pending review. The buttons respect the source boundaries and minimum footage length. Undo restores the previous cut even if a trim crossed a shot change.

Choose a target of 1–15 Shorts. The default is 10. Each generated timeline must contain at least 15 seconds of footage after trimming and frame rounding. Title cards, repeated ranges and gaps do not count. Generated previews and exports verify encoded frame counts without cloning the last frame. If a template would cut too much, Reelio keeps the continuous source range. Auto ranks complete dialogue, sustained action and vocal reactions across the recording. A second search compares motion to the surrounding picture activity, so a loud soundtrack elsewhere cannot mask a visual highlight. Sustained motion close to a vocal change boosts that reaction in Auto. Voice reactions ranks acoustic impact alone.

Selection considers the full list before saving a pool of up to 40 candidates. It looks for strong examples of each kind and searches less represented time ranges, then revisits the remaining candidates. Reelio skips repeated dialogue and alternate cuts of one event. Nearby cuts can share up to five seconds of context when their payoffs stay separate. Lower-confidence picks are labeled. When one long cut blocks multiple standalone moments, Reelio also tries taking earlier endings first. The response includes a target, the selected candidates and a reason when fewer qualify.

The browser requests up to three editable timelines at a time so the first thumbnails appear early. If one fails, Reelio tries available alternatives. Selecting a thumbnail queues 360 × 640 and 640 × 360 Eco previews with independent framing and caption placement. A new selection cancels unfinished previews. The renderer caches results by revision, source identity and layout. No agent takes part in this workflow.

The highlights ranking request accepts `mode` set to `auto` (API default), `dialogue`, `visual_first` or `voice_reactions`. All four use the same cached analysis. Recordings with older picture or voice measurements need one fresh pass. Visual-first favors lasting changes in composition, localized subject motion and action that builds and releases. The scanner checks samples at 125 ms intervals in changing sections and discounts global brightness changes and small camera shifts. These measurements can miss subtle expressions or mistake a scene change for a reveal.

Auto also considers isolated broadband sounds that vary in intensity over several frames. These can include impacts and breath sounds. Review the evidence before interpreting a reaction. The local detector uses NumPy on 40 ms frames of the existing 8 kHz audio. It checks periodicity, spectral peaks and changes in the spectrum before recording per-second voiced duration, level and pitch statistics.

The scorer compares voiced seconds to nearby speech within 45 seconds, excluding the closest three seconds. It looks for a level rise of at least 5 dB with a pitch shift or increase in pitch variation of at least two semitones. It also checks for sustained, modulated drops in pitch. With too little nearby speech, it requires sustained variation in both pitch and volume within the vocalization. Timed speech provides extra support. Generic peaks contribute only to the separate audio component. Consecutive bursts are grouped across analysis chunks. The scorer looks for pauses around the setup and payoff and extends cuts to cover intersecting transcript cues.

To repeat the browser check, start a test instance of Reelio with a disposable project directory. With the optional Playwright dependency and local Chrome installed, run the following from the repository root. The first command creates a 135-second fixture, plays both previews, exports the first timeline and checks cancellation and cache reuse. The second command takes a separate local recording.

```sh
backend/.venv/bin/python scripts/verify_shorts.py --output artifacts/shorts-action
backend/.venv/bin/python scripts/verify_shorts.py --dialogue /path/to/dialogue.mp4 --output artifacts/shorts-dialogue
backend/.venv/bin/python scripts/verify_shorts.py --ten --output artifacts/shorts-ten
backend/.venv/bin/python scripts/verify_shorts.py --few --output artifacts/shorts-few
backend/.venv/bin/python scripts/verify_shorts.py --mixed --output artifacts/shorts-mixed
backend/.venv/bin/python scripts/verify_shorts.py --portrait --output artifacts/shorts-portrait
backend/.venv/bin/python scripts/verify_shorts.py --formats --output artifacts/shorts-formats
```

The backend test `test_five_minute_highlights` generates a 300-second recording with held reveals, timed hooks, a synthesized vocal change, a decaying impact and a loud static passage. It checks ten unique projects and their video frame counts. The ten-moment browser check alternates visual activity and synthesized reactions over 200 seconds. It checks event coverage, playback of all ten pairs, the last timeline and all three MP4 formats. The shorter fixture checks for two independent moments in 40 seconds and an explanation of the count.

The mixed check uses FFmpeg's `flite` filter to synthesize early Q&A, a loud electronic effect and a later vocal reaction spanning the first minute boundary. It checks both modes, their shared analysis, the ranking and the exported reaction. It runs with or without a cached speech model.

The formats check uses the same speech generator with a 1920 × 1080 test pattern. It clicks each export option on the same result, plays the MP4s and compares frame counts, decoded audio, edge markers and the timing of two flashes and tones. The formats and portrait checks require a cached speech model for caption correction and placement. The portrait check uses a 540 × 960 source. Both dismiss the upload confirmation without sending anything. Each click submits a single clipping batch item with the draft ID, revision and `format` set to `original`, `horizontal` or `vertical`. The latter remains the default for existing clients.

## Optional agent editing

Use **Start with your agent** or **Use this style** to upload source footage and, optionally, a local reference. Select a signed-in agent, authorize it for the project, and start editing. Reelio creates the project and opens it in the editor. `reelio --editor` and `reelio --project UUID` open the workspace and a specific project respectively. Existing `#editor` links still work.

The AI Director on the right shows planning progress and the edit proposal. Expand the shot count to review source filenames and time ranges in playback order. The footage total sums the selected ranges. Export duration can differ because of frame rounding, audio, or scenes. **Approve edit** applies an undoable version and prepares a playable preview. **Request a change** creates a new proposed version without losing the preceding preview. **Approve and export** is a separate checkpoint. The media library, live preview, manual editing tools, and timeline remain available.

## Connections and data

The browser checks for installed clients and their sign-in status. Sign in to Codex or Claude Code in the respective client once. Reelio does not ask for a paid API key and does not change the client's configuration. Codex uses `exec --json` with structured output and Claude Code uses print mode with a JSON schema. Reelio runs the clients in isolated working directories with tools restricted and validates their output before building a Director plan. Existing external MCP onboarding is still available. [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) · [Claude Code programmatic usage](https://code.claude.com/docs/en/headless)

When refining an applied version, the client can use its previous cut list to change a particular shot. Reelio sends only numbered sources and time ranges from a matching applied edit. A manual trim, move, added shot, or scene protects the current arrangement from replacement. Reelio then applies the treatment while preserving existing cuts. The editor resolves filenames locally.

An authorized request sends the user's instruction, numerical details about the selected source videos, and measured traits from up to eight seconds of each analyzed reference. The agent does not receive filenames, paths, project identifiers, raw video or audio, transcripts, preview images, or editing tools. The agent can propose shot ranges, an opening title, title accent, aspect ratio, pacing and style. Reelio measures media locally and runs its existing cut, text, camera, color, sound and render operations. These inputs support pacing and general look transfer. They do not support semantic inspection of arbitrary frames or dialogue by the external agent.

Reelio can build timed captions locally when the optional speech runtime and cached model are available. It reports when captions cannot be generated. Manual content and user approval requirements remain in effect. A failed or cancelled proposal does not edit the timeline. Saved plans and the project’s last agent session can be reopened. The provider quota applies to the existing account. Usage-limit failures appear in the Director and can be retried later or with the other client.

## Agent source and reference sampling

The browser planner measures up to three sources and two references. For videos shorter than 16 seconds it analyzes up to eight seconds from the beginning. Longer recordings use four seconds at the opening, two around the midpoint, and two at the end. The agent can select shots in the first hour, so longer recordings use that hour for sampling. The eight-second budget applies separately to each video.

Each interval has its own source-relative start and absolute cut times in seconds. Gaps between samples contribute no cuts. The local analyzer compares all three color channels. The planner can use contrast, saturation, movement, silence, audio activity, candidate beats and the number of nearby cuts to guide an edit. These measurements are estimates. The client receives no filenames or video frames from this analysis. Earlier cached reports remain available by ID. A new request measures the footage with the updated color comparison.

## Design and media

The interaction was informed by OrionEdits' public homepage, before/after skill demos, and editor and agent walkthroughs. The layout builds on Reelio’s existing homepage and editing workspace. [OrionEdits homepage](https://orionedits.com/) · [Editor walkthrough](https://orionedits.com/docs/tutorial/editor/) · [Agent walkthrough](https://orionedits.com/docs/tutorial/mcp/)

The homepage offers six agent templates. [Short-form templates](short-form-examples.md) work without sample videos.

The previous gallery used Reelio’s original outputs and short excerpts from its licensed Phase 12 verification materials. The clean-cut comparison used the same raw source for both versions. The short-form gallery uses only the 13 Reelio-rendered Fold Lamp examples. See [asset credits](../frontend/src/assets/NOTICE.md).

## Verification

The local npm package was installed outside the checkout on Ubuntu x64. The launcher opened the homepage, and its project option produced a working deep link. In the browser, authenticated Codex used an imported Earth clip and a local reference to propose two versions. The first plan paused at edit approval with revision zero. The workflow rendered a preview, applied the natural-language refinement, and waited for a separate export approval. The measured output contained 60 H.264 frames at 30 fps, 1920 × 1080 pixels, two seconds of video, and an AAC stream. Cancelling a third request during planning kept revision two and its export. Screenshots were captured with Chromium at desktop and mobile viewport sizes. Claude Code was unavailable on the verification host.

The 13 December 2026 approval test used a synthetic moving chart, generated tone and a hue-shifted reference. A signed-in Codex session returned a two-second selection. The browser displayed the filename and source interval at revision zero. It showed the revised title before a second approval and exported the result at revision two. FFprobe measured 60 frames at 30 fps, 1920 × 1080 H.264 and AAC over two seconds. FFmpeg decoded both streams in full. A separate 390 px browser session opened the completed result. Cancelling the next request preserved the revision. This test used the Codex client only.
