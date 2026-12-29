# Reelio

Reelio is a local-first video production platform. Create and reopen local projects, import media, edit the shared timeline,
transcribe speech, animate graphics, mix audio, and export a styled MP4 from the React app or a local MCP client.

[Working prototype, screenshots and verification](docs/prototype.md)

Choose a ratio above the preview or in Generate Shorts to [reframe a project, adjust individual clips and export several sizes](docs/aspect-ratios.md).

Open **Ready-to-Go Templates → Build a template** to [learn an editable recipe from a reference video and apply it to other footage](docs/reference-templates.md).

Choose an editing intensity in Ready-to-Go Templates or Generate Shorts to [automate an edit, compare it with the source cut and download the result](docs/advanced-automated-editing.md).

Open **Workflows** inside a project to run and review a clip workflow, approve edits and exports, or resume an interrupted run. See [Persistent workflows and recovery demo](docs/workflow-orchestration.md) for the DAG format, API and MCP tools.

Open **Workflows → Media intelligence** to [find scenes, rank highlights and transcribe selected ranges](docs/media-intelligence.md) in imported videos.

Open **Workflows → New AI Director production** to turn a brief into a reviewed edit and MP4. See the [multi-agent guide and browser demo](docs/multi-agent-director.md).

For local inference, optional signed-in providers, and external transmission controls, see the [model gateway guide](docs/model-gateway.md). Open **Workflows → Models and usage** to configure routing.

## Local installation

Use the npm CLI to run the compiled browser editor and backend from a single loopback address. The CLI uses an isolated Python environment and keeps projects outside npm caches. Choose a Shorts category, upload a video and pick a template for up to 15 editable clips in standard or custom aspect ratios. No prompt, account or model download is required. Manual editing, templates and optional agent-assisted editing are also available. [Browser-led editing guide](docs/automation-first.md)

```sh
npm ci
npm run pack:cli
npm exec --ignore-scripts --package ./artifacts/cli-distribution/reelio-0.15.6.tgz -- reelio
```

See the [installation guide](docs/install.md) for building or installing a local tarball, system requirements, optional engines, updates and MCP setup. The registry commands `npx reelio` and `npx --package @your-scope/reelio reelio` are proposed distribution forms. No package has been published. [Clean-install verification and benchmarks](docs/cli-verification.md)

## Development prerequisites

- Node.js 22.13+ or 24+ with npm
- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH
- [FFprobe](https://ffmpeg.org/download.html) 6.1+ with the `fd` protocol for media imports.
  Most FFmpeg packages include it. Verify the installation with `ffprobe -protocols`.
- FFmpeg 6.1+ with the `fd` protocol, `libx264`, and AAC encoding for export.
  Use a build with libass for captioned exports. Check with `ffmpeg -filters`.

Install the JavaScript and Python dependencies from the repository root.

```sh
npm ci
uv sync --project backend --locked
```

The repository includes `package-lock.json` and `backend/uv.lock` for
reproducible installs. uv creates and manages `backend/.venv`.

## Local development

```sh
npm run dev
```

Open [Reelio](http://127.0.0.1:5173). The app checks
`GET /api/health` through the Vite proxy and shows whether it can reach
FastAPI. The backend is available directly at
[http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health) and
serves its [OpenAPI schema](http://127.0.0.1:8000/openapi.json).

Both services bind to `127.0.0.1` and reload as you edit. Use
`Ctrl+C` to stop them. To run them independently, use `npm run dev:api`
and `npm run dev:web` in separate terminals.

Defaults work without a `.env` file. To configure the combined
launcher, copy [`.env.example`](.env.example) to `.env` at the repository
root and set the values you need. If you start the services separately,
set the corresponding environment variables in both shells as needed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `UVICORN_PORT` | `8000` | FastAPI port and the Vite proxy's destination port |
| `REELIO_WEB_PORT` | `5173` | Vite development server port |
| `REELIO_PROJECTS_DIR` | `data/projects` | Root for all project data. Relative paths are relative to the repository root. |
| `REELIO_WHISPER_CACHE` | `data/whisper` | Local cache for speech model weights. Relative paths resolve from the repository root. |
| `REELIO_CHROME` | PATH discovery | Absolute path to a local Chrome or Chromium executable for Motion. |
| `REELIO_MOTION_CONCURRENCY` | `1` | Performance-mode motion frame workers, from 1 to 4. |
| `REELIO_NODE` | `node` | Node.js executable used by the local renderer. |
| `REELIO_FFMPEG` | `ffmpeg` | FFmpeg executable name on PATH or absolute path to the executable |
| `REELIO_FFPROBE` | `ffprobe` | FFprobe executable name on PATH or absolute path to the executable |

Vite supplies the same-origin API proxy in development and local preview.
A standalone static host for the built frontend would need to route
`/api` to the backend.

## Battle Studio

Open **Battle Studio** to stage an original anime or cinematic duel, edit its choreography and generate shots with the local procedural rig or configured video models. Review individual takes, regenerate selected shots and export an editable cut with music and impact cues. See the [Battle Studio guide](docs/battle-studio.md).

## Generation studio

Open **Create Video** on Home or **Generate video** in a project. Build a storyboard from text, photos, screen recordings, existing footage or manual takes. Render motion graphics locally or select a configured generation graph per scene. Review, regenerate, edit and export without intermediate downloads. External jobs require approval for charges and media. See the [Generation studio guide](docs/generative-video.md) for workflows, setup and verification.

## Automated video production

Select a moving example under **Ready-to-Go Templates**, choose a local recording and click **Create video**. **Entire video** keeps the complete recording. Tracking and montage templates sample the picture for camera movement or shot joins without ranking highlights. Choose **Generate Shorts** instead to pick multiple moments. Horizontal imports default to **Classic Blur** unless you chose another template.

- **Change Template** recompiles the look against the existing cut. **Quick Customize** changes layout, placement, treatment and vertical resolution. Use the checkboxes to work on selected projects or apply one template to all.
- **Generate Captions** first uses any timed dialogue already saved. Clicking it also authorizes local Whisper tiny for missing dialogue on the chosen cuts. Recognition requires the optional transcription package and cached weights. Each speech request covers at most two minutes.
- **Download** renders a vertical MP4. **Download Selected** and **Download All** package multiple results in one ZIP. Local renders run sequentially, with lightweight previews, automatic NVENC probing for eligible final renders and software fallback. Retry the same export to reuse completed files in the current results view.
- **Open in Editor** opens the editable child project in another tab. Return to results to see saved changes. After a refresh, **Resume last results** reopens the saved projects in that browser tab. **Open Editor** on Home still opens the standalone workspace.

### Template registry and MCP

[templates.json](backend/reelio_core/templates.json) defines the shared catalog. Add a compatible definition and its rendered MP4 under `frontend/src/assets/templates/<id>.mp4`. Rebuild the frontend and restart the API. The editor collection is available under **Background → Production templates**. Existing source media and generated layers remain in the project. Template changes replace owned layers while keeping source cuts and subtitle text. Motion titles use the optional local renderer.

1. Use `list_production_templates` with a project UUID. Import local media and read the current timeline revision.
2. Call `automate_video` with a source asset ID and a plan specifying `revision`, `template_id` and `output.width` (720 or 1080). For highlights use `scout_short_highlights`, poll analysis status, then call `rank_short_highlights` and `generate_shorts_batch`.
3. Use `apply_short_templates` with the parent project ID, a list of child project IDs and revisions in `request.items`, and `request.look`. Omit the template ID to change just the background or width. Use `apply_project_template` for an existing editor project.
4. Call `generate_short_captions` with saved dialogue or an approved clip speech run. Use the returned revision for `preview_short` and `export_shorts_batch`. An agent cannot grant its own speech approval.

After `npm run build`, run `backend/.venv/bin/python scripts/verify_automation_templates.py` for the local Chrome import, restyle, edit and download test. Run it with `--speech` to check local recognition separately.

## Dynamic video backgrounds

Under **Ready-to-Go Templates** on Home, choose **Classic Blur**, **Cinematic Blur**, **Dynamic Fill**, **Anime Shorts** or **Podcast Shorts** and select a local video. Reelio prepares an editable project and shows the clipping options. To work on an existing cut, open **Background** in the editor and pick a preset.

The foreground fits inside a 9:16 canvas. At full width, reduce **Foreground scale** to make room for horizontal movement. **Background X** and **Background Y** move the enlarged layer within its available crop. Increase zoom for more travel. For a still or custom video, use **Import media** in the Media library, then select the asset under **Background type**. Custom video loops silently on the timeline clock.

Changes appear live and save to timeline history. Use **Undo**, **Redo** or **Remove background** to return to earlier framing. The background takes precedence over camera crops while enabled. Choose **Eco** and **Preview quality → 360p proxy** on slower hardware. In the Background panel choose **720 × 1280** or **1080 × 1920**, then **Export → Export MP4**. The regular editor export keeps a common supported source frame rate. Mixed rates use the project clock. The separate Shorts layout and original-frame exports retain their own framing.

### Local automation

Read presets with `GET /api/visual/backgrounds` and current settings with `GET /api/projects/{id}/timeline/state`. Submit a revision-checked `POST /api/projects/{id}/visual/edits` with a body such as

```json
{"revision": 1, "edit": {"operation": "video_background", "preset": "cinematic-blur", "settings": {"blur": 65, "width": 720}}}
```

The typed MCP tool `set_video_background` takes `project_id`, `revision` and the same optional `preset`, `settings` and `remove` fields. Send only changed settings to patch a look. Use the returned revision for the next edit. Set `remove` to true on its own to clear the composition. Image and video modes use an imported `asset_id`. Positions are fractions from 0 to 1, blur ranges from 0 to 100, and border width and corner radius are fractions of canvas width. All processing stays local.

Run `backend/.venv/bin/python scripts/verify_background.py` after `npm run build` to exercise the local browser workflow on disposable projects with Chrome, Playwright and FFmpeg. The five homepage videos are generated by `scripts/render_background_examples.py` using the same compositor.

## Create Video

Choose **Create Video** on Home. Add a brief, local media or both. Plan with offline rules or approve a structured request to a signed-in Codex or Claude Code client. Review the storyboard, revise individual shots, then assemble and export the editable timeline. FFmpeg handles simple titles. Layered media requires the optional Remotion renderer. [Workflow, provider comparison and limitations](docs/create-video.md)

## Generate Shorts

Choose **Anime**, **Podcast**, **Movie** or **eSports** on Home. Upload a video, choose the count and select one template for the batch. **Pick for me** randomly selects an available template. You can switch before clicking **Generate Shorts**. To use **Two-Speaker Split**, confirm both speakers are in the same frame. **Gameplay + Facecam** needs a separate video synchronized from the start and at least as long as the main recording.

**Anime Showcase** fits the entire picture in a centered window. Select a source still or local image, then set the dimming, window size and channel header. **Save branding preset** remembers the channel, handle, headline and avatar in this browser. Formatted previews and exports composite the header and backdrop around the captioned video. **Original quality** keeps the source canvas. **Anime Kinetic** uses tighter timed phrases, individual word accents and a reaction zoom. **Edit with Agent** opens a revision-scoped proposal before export. Play it, apply it or discard it. **Undo edit** restores the previous timeline. Use **Captions & motion** to adjust the result.

Generation starts with saved subtitles or an uploaded SRT, VTT or JSON transcript. For just one draft, choose **Transcribe this short**, approve the local task, review the words and choose **Add editable captions**. Without timed speech, it still ranks picture and sound and skips unavailable captions. Podcast defaults to **Complete thoughts**, which prioritizes timed hooks and answers. The other three categories default to **Visual-first**.

Reelio copies the video to its local project store, analyzes the full duration in one-minute chunks and shows thumbnails and source ranges. It renders the selected pair one at a time in Eco mode. Keep the page open while it works. To try again with saved analysis, use **Resume generation** after cancelling or **Use a video from a project** on the upload screen. Importing a new file creates a new project.

**Auto** looks for action, complete dialogue and strong changes in vocal delivery. It gives extra weight to motion near a vocal reaction. Choose a target of 1–15 distinct moments, with 10 as the default. Each generated Short needs at least 15 seconds of source footage. Set minimum and maximum lengths between 15 and 60 seconds. Each pick uses a separate source interval. If fewer qualify, it shows how many it found and why. Use the shared play control when both previews are ready.

**Natural** keeps pauses. **Balanced** and **Brisk** shorten quiet, still passages while protecting timed speech and the highlight. Inspect the quality score and its evidence, then approve or reject individual drafts. Reelio skips rejected moments on the same asset by default. See [Intelligent Shorts and benchmark results](docs/intelligent-shorts.md).

For anime, gameplay and silent scenes, try **Visual-first**. It favors held reveals and localized action. Lower-confidence picks are labeled.

For streams, choose **Voice reactions** to focus on changes in voice level and pitch. Reelio includes setup and follow-through around each reaction. It can pick a laugh or shout without captions. Use **Run Auto** or **Find voice reactions** on the results page to switch modes using the same analysis.

Voice measurements compare nearby speech without identifying speakers. A speaker change or music with voice-like harmonics can fool the detector. Check the measured changes and preview before posting. If no vocal change qualifies, try Auto.

Choose a thumbnail to compare the 360 × 640 and 640 × 360 previews. They share one playhead and one audible stream. Narrow screens show tabs. The fullscreen button expands either view with the shared controls. Press Escape to return. Choose **Fit**, **Fill**, **Split screen** or **Use camera** for each format, or drag the picture to override the crop. Vertical guides appear only in the preview. Caption placement is independent in each format.

**Edit** trims a continuous pick and corrects timed captions in a single history entry. For multi-scene templates, use **Open in Editor**. Results refresh from the saved revision. Changing a layout or saving timeline edits clears approval.

- **Export Vertical** produces 720 × 1280 or 1080 × 1920. Auto follows a visible speaker or action. You can choose the template camera or a fixed crop instead.
- **Export Horizontal** produces 1280 × 720. Most templates fit the whole picture, with padding as needed.
- **Original quality** keeps the full source frame at its original dimensions and aspect ratio. The renderer supports even dimensions up to 3840 pixels per side and 4K UHD total pixels.

Vertical template exports use the common source frame clock where supported. Mixed clocks use the project rate. Check multiple clips to queue one batch per selected format. Each completed file gets its own download link.

**Approve** opens a local title and description draft. Scrub to a frame, select **Use current frame as thumbnail** and click a thumbnail to download its JPEG after exporting. To enable optional private uploads, start the backend with a short-lived `REELIO_YOUTUBE_ACCESS_TOKEN` for the intended channel with the [YouTube upload scope](https://developers.google.com/youtube/v3/docs/videos/insert). Keep the token out of project files. Save any metadata changes, choose **Upload privately** for the desired export and confirm. Only that MP4 and its title and description go to YouTube. Thumbnails remain local. Reelio has no publish action or automatic retry.

The local scorer uses four low-resolution frames per second, audio activity, silence and timed speech. It refines motion in active windows and checks for repeated picture sequences. **Follow action by shot** follows the center of motion. **Track speaker** uses the optional OpenCV camera extra to locate faces and estimate the speaker from mouth movement during voiced intervals. Check the crop manually for rapid cuts, small faces and overlapping voices. It looks for sustained changes and complete dialogue cues. Fast transitions can be missed, and a strong score does not establish what happened on screen. Reelio uses attached transcripts, saved project speech or an already installed local speech engine with cached weights. Without timed speech it shows that captions are unavailable. To add your own transcript, open the source project's **Intelligent clipping** workspace, import timed subtitles and choose the same video from the homepage.

## Projects and media

From the landing page, select **Open Editor**, then **Import media** or
drop files into the media library. You can choose multiple videos, audio
files and images. With no open project, Reelio creates an untitled project
and adds the first video to its timeline. A portrait first video starts a
9:16 project. You can also create a named project or reopen one from the
project switcher.

Reelio copies each file into the project's media directory and keeps your
original file intact. Project data lives in `data/projects/<project-id>/`
by default. Keep the `project.json` manifest and the `media/` directory
together when backing up a project.

Imports are limited to 16 GiB per file. Reelio accepts supported MP4/MOV,
Matroska/WebM, WAV, MP3, FLAC, Ogg, and still JPEG, PNG, WebP, BMP, or TIFF
inputs. Codec coverage depends on the FFprobe build. If FFprobe is
unavailable, the health check and project creation and loading still work.

## Editing and export

Use **Add to timeline** to append a library asset. Select a clip on the
timeline to trim, split, move, or delete it. The UI accepts seconds with
up to six decimal places. Trim changes the source range while keeping
the timeline start fixed. Split uses an absolute timeline time within
the clip. **Delete** leaves a gap. **Ripple delete** shifts later clips
on that track left by the deleted clip's duration. Other tracks and
existing gaps are preserved. Clips on the same track can touch at
their boundaries. Overlapping clips on the same track are rejected.

**Undo** and **Redo** keep up to 50 timeline edits across restarts.
Importing an asset leaves edit history intact. Each edit uses a revision
number. If another client has changed the timeline, reload it before
retrying.

Open **Export** and choose **Export MP4** to render the current revision.
Reelio shows progress, offers cancellation and plays the output when ready. Picture export uses video clips with known duration on the first picture track.
Use the Audio Inspector for independent audio tracks.
The exporter fills gaps with black video and silence, preserves the first
audio stream when present, and produces H.264 video with stereo AAC.
Clip and gap boundaries round to the nearest output frame.

Exports are stored in `data/projects/<project-id>/exports/<job-id>.mp4`.
Exports, previews, proxies, transcription and pause detection share one heavy-work slot. The server keeps recent job statuses
in memory, while the MP4 files persist on disk. Exports support even
dimensions within 4K UHD pixel limits, 1–120 fps, up to 200 clips,
and up to two hours of timeline duration. A clip must occupy at
least one output frame.

## Typography and local transcription

Install the optional transcription runtime before starting Reelio. This
installs faster-whisper and CTranslate2 without fetching model weights.
Editing text, reading cached transcripts, and exporting captions do not
require the optional inference runtime.

```sh
uv sync --project backend --extra transcription --locked
npm run dev
```

Open a project and choose **Captions**, or expand **Typography** in the Inspector. Choose
an imported video or audio asset, a model, and optionally a language code.
CPU INT8 is the default. CUDA is optional and requires compatible NVIDIA
CUDA and cuDNN libraries. Reelio detects the spoken language when the
language field is empty. The editor shows the approximate model download
size and lets you approve the download for that request.

| Model | Approximate first download |
| --- | --- |
| Tiny | 76 MB |
| Base | 146 MB |
| Small | 467 MB |

Sizes include the primary weights and may vary slightly with model
metadata. Subsequent requests can use local weights. Model files come
from the [faster-whisper model repositories](https://huggingface.co/Systran).
GPU requirements follow [faster-whisper's installation guide](https://github.com/SYSTRAN/faster-whisper#gpu).

**Transcribe** starts a background job. When the transcript is ready,
you can correct individual segments or select **Generate captions** to
create all captions in one undoable timeline edit. Transcripts are stored
separately and reused for unchanged asset bytes, model, and language
selection. Correcting a transcript does not change already generated
captions. To apply corrections, generate again with replacement enabled.

Generated captions use source time and follow every occurrence of that
asset through trims, splits, moves, and ripple deletion. Removing a
clip hides its caption occurrence. If you re-add the media, the source
captions reappear. Editing one source-linked caption applies to all of
its occurrences. Manual text uses absolute timeline time.

The Caption track shows mapped intervals. Scrub the preview or select a
caption block to preview its style and timing. **Text styling** controls
font, size, weight, colour, background, position, alignment, outline,
shadow, and opacity. Choose Minimal, Cinematic, Bold, Podcast, Keyword
highlight, or Karaoke. Keyword highlight accents matching words as they
are spoken. Karaoke progressively fills words at word starts.

Changes to text or timing clear stale word alignment for that segment or
caption. Use a static preset for corrected transcript segments, or retain
the timed original for a word effect. The browser preview approximates
the export's font and layout. The exported video is the final reference.

**Export MP4** burns visible typography into video using ASS subtitles and
keeps the existing AAC audio output. Export requires a libass-enabled
FFmpeg build. If a font family is unavailable, libass can use installed
fallback fonts. Install a font that covers the glyphs you need. ASS export
rounds subtitle changes to centiseconds. Text that extends beyond the
video, or visible text intervals that collapse at ASS precision, must be
adjusted before exporting. The Cut export limits continue to apply.

## Motion graphics and transitions

Open **Motion** in the Inspector. Apply a preset or add a component,
select it on the track, and edit its layout, colours, opacity, and
animation. Keyframe offsets are measured from the element start.
Keyframes can animate position, scale, rotation, and opacity. Each
keyframe's easing controls the interval leading into that keyframe.

Reelio provides animated text, lower thirds, title cards, rectangles,
circles, callouts, counters, progress bars, bar charts, image overlays,
and browser window mockups. Browser mockups display supplied text and
shapes. Import a still image and select it by asset ID for image overlays.

Primitives include fades, slide, scale, rotation, bounce, spring,
reveal, pop-in, and circular mask reveal. Easing choices are linear,
ease-in, ease-out, and ease-in-out. A preset creates one editable element
and is one undoable action. Text and component properties remain
separate from animation definitions.

Choose a transition at two touching clips on the same track. Crossfade,
slide, wipe, fade through colour, and scale are picture effects centred
on that cut. Reelio composites adjacent edge frames over the current
picture. It leaves clip placements, audio, and caption timing intact.
The selected duration must fit on both sides of the cut and cannot overlap
another transition on that track. Remove an attached transition before a
Cut edit that would invalidate it. Export requires at least one output
frame on each side of the transition.

**Render preview** creates a composited preview of the current revision. Choose
a **Preview quality** proxy in the program monitor to transcode just the
active video for interactive playback. Reelio reuses a ready proxy across
timeline edits and an identical rendered preview within the current API
session. **Export MP4** uses project resolution.

| Mode | Preview bounds (landscape) | FFmpeg codec threads | Remotion workers |
| --- | --- | --- | --- |
| Eco (default) | 640 × 360 | 1 | 1 |
| Balanced | 1280 × 720 | 2 | 2 |
| Performance | 1920 × 1080 | 4 | 1–4 via `REELIO_MOTION_CONCURRENCY` |

Portrait previews swap the width and height bounds. FFmpeg filters use one
thread. Eco and Balanced lower FFmpeg and Remotion process priority where
`nice` is available. Performance tests NVENC with a real frame at first use
and falls back to libx264 if unavailable or the encode fails. Chrome may
still dominate cold motion exports. Install Chrome or Chromium locally and
configure `REELIO_CHROME` if automatic discovery does not find it.
Use `npm ci` to install the pinned renderer workspace. Motion streams
only the active frame ranges to disk. Each job supports up to 32
disjoint ranges, 6,000 motion frames, and 8 billion motion-frame
pixels. Lower the resolution or shorten the graphics if a job exceeds
the budget. Plain cuts and caption-only exports continue to use FFmpeg.

Run `npm run demo:motion` to generate a synthetic project and a playable
MP4 under `artifacts/motion-demo`. Point `REELIO_PROJECTS_DIR` at
`artifacts/motion-demo/projects` to open the generated project in Reelio.

### Motion API

Project routes below use the prefix `/api/projects/{project_id}`.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/api/motion/presets` | List structured motion recipes. |
| GET | `/motion` | Read elements, transitions, and the current revision. |
| POST | `/motion` or `/motion/presets` | Add an element directly or apply a preset. |
| PATCH | `/motion/{element_id}` | Update timing, layout, properties, or animation. |
| PUT | `/motion/{element_id}/keyframes` | Replace the element's keyframes. |
| POST | `/motion/{element_id}/delete` | Remove an element. |
| POST | `/motion/transitions` | Add a picture transition to a touching clip pair. |
| POST | `/motion/transitions/{transition_id}/delete` | Remove a transition. |
| POST | `/motion/preview` | Queue a reduced-resolution MP4. Poll the returned job ID through the existing export API. |

### Remotion licensing

Motion uses Remotion 4 under Remotion's source-available proprietary
license. The published Free License includes eligible individuals
and teams of up to three people, subject to its terms. Organizations
that do not qualify need the applicable Company or Enterprise license
for production use. Remotion classifies video-editor automation under
its Automators terms, including render reporting where required.
Confirm eligibility, reporting, and distribution terms before shipping
or running a commercial deployment. Reelio accepts only structured
parameters for its built-in compositions and does not accept user
composition code. [Remotion terms](https://www.remotion.dev/docs/terms) ·
[Remotion license FAQ](https://www.remotion.dev/docs/license/faq).

## Audio Engine

Open **Audio** in the editor. Import music or narration, choose it in the Audio
Library, and place it on a new or existing dialogue, music, voiceover or effects
track. Click a track name for gain, mute and solo. Click a clip to move, trim, split,
delete, loop, fade or automate it. Gain automation uses one `seconds, dB` pair per
line, relative to clip start. **Preview mix** renders a small, revision-pinned
preview without loading the motion renderer. The live picture monitor plays
embedded source audio. Use the mixed preview to hear independent tracks and processing.

- **Detach selected video audio** creates an independently editable dialogue
  clip and mutes the matching picture clip's embedded track. Attached audio follows
  picture trims, splits, moves and deletions. Detached audio stays at its own
  timeline position. Both halves of a split picture clip retain source suppression.
  Use **Restore source audio** to explicitly re-enable that picture clip.
- **Apply dialogue preset** enables loudness normalization, compression and basic
  noise reduction. **Auto-duck under source dialogue** applies the defaults for
  the first music track. Advanced settings select either embedded audio or a
  dialogue or voiceover track as the key and set threshold, ratio, attack and release.
- **Sync effects to motion and cuts** places accents at motion starts and transitions
  using minimum spacing and overlap rules. The included Whoosh, Impact, Pop, Click,
  Rise, Transition and Notification are original waveforms synthesized from code
  under the repository's [Apache-2.0 license](LICENSE).
- **Load source waveform** generates a compact peak envelope. The local signal
  analyzer also returns periodic beat candidates, transients, peaks, quiet
  intervals and signal activity. Interpret activity as dialogue when analyzing
  an isolated dialogue source. The detector uses signal level and periodicity,
  so overlapping music and speech need separate sources for reliable interpretation.

In the AI Director, **Audio options** adds opt-in smoothing for Clean Cut and
dialogue enhancement for Podcast Polish. Podcast Polish can duck optional imported
music. Cinematic Intro and Product Showcase support synchronized effects and
optional music with fades. Caption Studio keeps its source timing and the existing mix.

### Audio analysis and MCP

`GET /api/projects/{id}/audio/analysis/{asset_id}` accepts `kind`, `offset`
and `limit`. Analysis timestamps are source-relative integer microseconds.
`POST /api/projects/{id}/audio/edits` takes `revision` and one typed `edit`.
`POST /api/projects/{id}/audio/preview` uses the export status and cancellation routes.

| Task | MCP tools |
| --- | --- |
| Read the mix and analyze sources | `get_audio_mix`, `get_audio_analysis`, `detect_beats`, `detect_silence` |
| Place or edit clips | `add_audio_clip`, `edit_audio_clip`, `delete_audio_clip`, `edit_audio_timeline` |
| Shape and automate a mix | `set_track_volume`, `apply_audio_fade`, `normalize_audio`, `configure_audio_ducking` |
| Add sound design | `list_sound_effects`, `add_sound_effect`, `apply_sound_design` |

### Demonstration

The demo uses synthetic Flite narration and an original procedural music bed.
It creates a loadable project with captions, motion, a transition, music, ducking
and sound effects. FFmpeg needs libflite for the demo's source generation.

```sh
uv run --directory backend --locked python -m reelio_render.audio_demo prepare
uv run --directory backend --locked python -m reelio_render.audio_demo baseline
uv run --directory backend --locked python -m reelio_render.audio_demo mix
uv run --directory backend --locked python -m reelio_render.audio_demo unducked
uv run --directory backend --locked python -m reelio_render.audio_demo dialogue
uv run --directory backend --locked python -m reelio_render.audio_demo verify
```

Use `--without-motion` on each render and verification command to isolate audio
overhead from Chromium. Outputs live in `artifacts/audio-demo`. Set `REELIO_PROJECTS_DIR` to
`artifacts/audio-demo/projects` when starting the local editor to open the demo.

### Phase 6 verification

The full 10-second demo decoded successfully with H.264 video and AAC audio.
Both streams start at zero and report 10.000 seconds. At the verifier's 8 kHz
resolution, both dialogue phrases aligned with the original soundtrack with a
measured offset of 0.00 ms. The decoded mix peaked at −7.68 dBFS. Ducking reduced
the measured 180 Hz music component by 14.48 dB during dialogue and 0.09 dB
in the quiet gap. These are signal measurements.

| Eco workload on Ryzen 5 5600H | Baseline wall time · CPU · peak RSS | Mixed wall time · CPU · peak RSS |
| --- | --- | --- |
| Cuts and captions | 1.34 s · 95% · 80 MiB | 2.05 s · 99% · 199 MiB |
| Full demo with cold motion rendering | 21.13 s · 134% · 462 MiB | 22.05 s · 131% · 458 MiB |

Each row compares one baseline and one mixed render of the same fixture.
CPU percentage uses one logical core as 100%. Peak RSS is the maximum reported
by GNU time. The cold-motion runs used a 320 MiB Node old-space limit and a
4 MiB semi-space limit. The logs and playable `mix.mp4` are in
`artifacts/audio-demo` after running the demo.

The API verification exercised all five skills with audio options, undo and
redo, and mixed playback exports in Eco, Balanced and Performance. SHA-256
checks confirmed that the input files and imported project copies stayed
unchanged. The automated suite covers combined captions, motion and audio
rendering, MCP edits through stdio, and cancellation through the shared queue.
All 80 backend, 12 frontend and 5 renderer tests passed, along with lint,
TypeScript checks and production builds. The passing suite used the same
Node heap limits as the cold-motion benchmark.

### Audio limits

- Analysis and rendering use the first audio stream in each imported asset.
  Signal activity and beat candidates are estimates based on the waveform.
- A mix supports 12 audio tracks and 250 clips. Analysis and exports support up
  to two hours. Picture export still uses the first picture track.
- Clean Cut and Podcast Polish require one primary video clip with its source
  audio attached. The live monitor auditions embedded audio. The mixed preview
  includes independent tracks, effects and ducking.

## Project API

| Method | Endpoint | Behavior |
| --- | --- | --- |
| POST | `/api/projects` | Create a project from JSON with a `name` and optional `settings`. Defaults are 1920 × 1080 at 30 fps. |
| GET | `/api/projects` | List project summaries, most recently modified first. |
| GET | `/api/projects/{project_id}` | Load a project's settings, assets, and timeline. |
| POST | `/api/projects/{project_id}/assets?filename=clip.mp4` | Import raw file bytes sent with `Content-Type: application/octet-stream`. Returns the new asset's metadata. |
| GET | `/api/projects/{project_id}/snapshot` | Read a project and its timeline revision from one snapshot. |
| GET | `/api/projects/{project_id}/assets/{asset_id}` | Read one asset's metadata. |
| GET | `/api/projects/{project_id}/assets/{asset_id}/content` | Play local source media with byte ranges. |
| GET | `/api/projects/{project_id}/assets/{asset_id}/thumbnail` | Retrieve a generated video thumbnail. |
| POST | `/api/projects/{project_id}/assets/{asset_id}/proxy` | Create a reusable lower-resolution proxy for a video asset. |
| GET | `/api/projects/{project_id}/timeline` | Read the timeline. New projects start with zero tracks. |
| GET | `/api/projects/{project_id}/timeline/state` | Read the timeline, revision, and undo/redo availability. |
| POST | `/api/projects/{project_id}/timeline/edits` | Apply an edit with `revision` and an `edit` object. |
| POST | `/api/projects/{project_id}/timeline/batch` | Apply 1–50 ordered edits as one atomic revision. Send `revision` and an `edits` array. |
| POST | `/api/projects/{project_id}/timeline/undo` | Undo using the current `revision`. |
| POST | `/api/projects/{project_id}/timeline/redo` | Redo using the current `revision`. |
| POST | `/api/projects/{project_id}/exports` | Start a background MP4 export using the current `revision`. Returns `202` and a job ID. |
| GET | `/api/projects/{project_id}/exports` | Read the latest retained job for this project. |
| GET | `/api/projects/{project_id}/exports/{job_id}` | Get the job status and any export error. |
| POST | `/api/projects/{project_id}/exports/{job_id}/cancel` | Request cancellation of an active export, preview or proxy. |
| GET | `/api/projects/{project_id}/exports/{job_id}/video` | Play or retrieve the completed MP4. Supports byte ranges. |

An add request looks like this, with the imported asset's actual UUID.
The `edit.operation` values are `add`, `trim`, `split`, `move`,
`delete`, and `ripple_delete`.

```json
{
  "revision": 0,
  "edit": {
    "operation": "add",
    "asset_id": "00000000-0000-4000-8000-000000000001",
    "source_start_us": 100000,
    "source_end_us": 1600000
  }
}
```

Add defaults to appending on the first track. Supply `track_id` to target
an existing track, `new_track_name` to create one, or `timeline_start_us`
to set a position. Split takes `timeline_time_us`. Move accepts
`timeline_start_us` and an optional destination `track_id`.

Project identifiers are UUIDs. The API returns `404` for an unknown project,
`422` for invalid input or media, `413` for excess upload size, and `503`
when FFprobe is unavailable. Stale revisions, unavailable undo or redo,
and an active export return `409`. A render-time failure appears in the
job status.

### Typography API

Project-scoped routes use the prefix `/api/projects/{project_id}`.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/api/typography/models` | Approximate model download sizes in MB. |
| POST | `/transcriptions` | Queue transcription for an `asset_id`. Defaults to Tiny, auto language detection, and CPU. Set `allow_download` only after approving the download. |
| GET | `/transcriptions` or `/transcriptions/{job_id}` | Read latest or specific job stage, error, and transcript ID. |
| GET | `/transcripts/{transcript_id}` | Page transcript segments with `offset` and `limit`. Optional `start_us`, `end_us`, and `include_words`. |
| PATCH | `/transcripts/{transcript_id}/segments/{segment_id}` | Save a text correction using the transcript revision. |
| GET | `/typography` | Page editable elements and mapped spans. Supply `at_us` for the active preview. |
| POST | `/typography/generate` | Generate or replace source-linked captions from a transcript as one timeline edit. |
| POST | `/typography` | Add text at absolute timeline timestamps. |
| PATCH | `/typography/{element_id}` | Edit text, timing, or style. |
| POST | `/typography/{element_id}/delete` | Delete an editable element. |
| POST | `/typography/{element_id}/style` | Apply a preset with optional font size, accent colour, or keywords. |

Typography mutations use the existing timeline revision and undo/redo.
Transcript corrections use a separate revision. Reelio runs one
transcription at a time with a 30-minute job deadline and a two-hour
source duration limit. Job statuses are held in memory. Successful
transcripts and model weights persist on disk.

## Checks

Run these from the repository root.

```sh
npm run lint
npm test
npm run build
```

The frontend uses ESLint and Vitest. The backend uses Ruff for linting and
format checks, and Pytest for the core and API. The frontend build also runs
the TypeScript compiler. Install FFprobe and FFmpeg with `libx264`
and AAC to run the full media and export integration tests. The MCP tests
launch the official SDK's stdio client and a temporary loopback API.
Routine tests mock speech recognition and download no models. Caption
rendering tests use local synthetic FFmpeg media.

## Repository layout

```text
frontend/   React app, shadcn/ui components, and frontend tooling
backend/    FastAPI, Reelio Core, FFmpeg orchestration, stdio MCP server, and Python tests
renderer/   Remotion compositions, animation evaluator, and controlled Node renderer
cli/        Installation, local service supervision and MCP client setup
docs/       Architecture, verification reports and guides
scripts/    Development launcher, packaging, benchmarks and workflow checks
```

The [current architecture](docs/current-architecture.md) maps the modules and follows an edit from import to export.
See the [Phase 0 baseline](docs/baseline-test-report.md) and [technical debt](docs/technical-debt.md)
for measurements and limitations. The [proposed architecture](docs/proposed-architecture.md)
and [implementation roadmap](docs/architecture-roadmap.md) describe future work.

## Connect an external agent with MCP

Reelio uses FastMCP from the official Python MCP SDK's maintained 1.x
line. After `uv sync --project backend --locked`, start the authoritative
API with `npm run dev` or `npm run dev:api`. Keep one API process per
project storage root. The agent starts a separate stdio server that
uses the same loopback API as the browser.

In the examples, replace `/absolute/path/to/Reelio` with your checkout
and `/absolute/path/to/media-inbox` with an existing directory containing
files you want to expose to the agent. Repeat `--media-root` to authorize
additional directories, or omit it to disable agent media imports.
The agent uses absolute paths under the allowed roots. For a different
backend port, update `--api-url` to the matching numeric loopback origin.

### Claude Code

Run this from the workspace where Reelio should be available.

```sh
claude mcp add --scope local --transport stdio reelio -- \
  uv run --directory /absolute/path/to/Reelio/backend --locked \
  python -m reelio_mcp --api-url http://127.0.0.1:8000 \
  --media-root /absolute/path/to/media-inbox
```

Use `claude mcp list` to check registration and `/mcp` inside Claude Code
to check the connection. [Claude Code MCP setup](https://code.claude.com/docs/en/mcp).

### Codex

Add the following to `~/.codex/config.toml`. If the client cannot find
`uv` on PATH, use its absolute executable path as the command.

```toml
[mcp_servers.reelio]
command = "uv"
args = [
  "run", "--directory", "/absolute/path/to/Reelio/backend", "--locked",
  "python", "-m", "reelio_mcp",
  "--api-url", "http://127.0.0.1:8000",
  "--media-root", "/absolute/path/to/media-inbox",
]
tool_timeout_sec = 120
```

Use `codex mcp list` to check registration and `/mcp` in the Codex CLI
to check the connection. [Codex MCP setup](https://developers.openai.com/codex/mcp).

### Director production sessions

Open **AI Director → Open production sessions** to create a brief, choose source and reference media, and build a local production plan. Reelio can analyze an authorized reference video and save a reusable style profile, structure podcast highlights as editable shorts, build product and explainer storyboards, treat talking-head footage and construct editable scenes.

Dry-run the typed plan, review its expected outputs, and approve individual stages. The session records completed edits, failures, renders and feedback. Use the editor's Undo and Redo to revisit completed timeline edits. Resume an interrupted plan from its saved checkpoint. If the timeline changed, review the latest revision and save a new plan.

Preview reports include the output clock, frame count, audio and technical findings. Reference measurements support approximate cadence, contrast, saturation and colour treatments. Use the compatibility report to see the limits of camera, typography and audio reconstruction. Approve specific preview frames in the editor when you want an external agent to see them.

See [agent setup and recovery](docs/agent-onboarding.md), [agent instructions](AGENTS.md), the [architecture](docs/architecture.md) and the [verified demonstration results](docs/director-verification.md).

Reproduce the synthetic demonstrations using FFmpeg, the locked backend environment and the optional local browser capture setup for the website fixture.

```sh
uv run --directory backend --locked python -m reelio_director.demo style
uv run --directory backend --locked python -m reelio_director.demo podcast
uv run --directory backend --locked python -m reelio_director.demo website
uv run --directory backend --locked python -m reelio_director.demo benchmark
```

The default output is `artifacts/director-demo/` with MP4s, representative JPEGs and a JSON verification report.

### Editing skills

The **AI Director** offers Clean Cut, Caption Studio, Podcast Polish,
Cinematic Intro and Product Showcase. Each applies a single undoable
timeline edit. Clean Cut and Podcast Polish currently require a single
primary video clip. Run them before adding timeline-positioned text,
motion or transitions. Caption Studio and Podcast Polish use local
faster-whisper with the Tiny model. The first download is optional and
requires approval. Product Showcase uses an imported still image over
video. Use **Custom AI Edit** to copy a project-aware brief and open the external agent setup.

### MCP tool reference

| Capability | Tools and behavior |
| --- | --- |
| Projects and media | `list_projects`, `create_project`, `get_project`, `import_media`, `get_media_metadata`, `get_timeline` |
| Cut and history | `add_clip`, `trim_clip`, `split_clip`, `move_clip`, `delete_clip`, `ripple_delete`, `undo`, `redo` |
| Atomic editing | `batch_edit` applies 1–50 ordered Cut commands in one revision and one undo step. |
| Editing skills | `list_editing_skills` describes local recipes. `apply_editing_skill` checks the revision and applies the recipe or queues local transcription. |
| Export | `cancel_render` requests cancellation. `export_video` starts a job. `get_export_status` returns its state and, on success, a local video URL. Omit the job ID to find the most recent retained export for that project. |

Read the current revision before editing. Lists and details use
`offset`, `limit`, and `next_offset`. Request `include_assets` for media IDs
and project settings, or `include_clips` for clip IDs and timings. Add and
split return the IDs they create. In a batch, set an add's `clip_id` or
a split's `right_clip_id` to a fresh UUID when a later command needs to refer
to it. A failed command aborts the whole batch and identifies the command
that failed. All cut times are integer microseconds.

If an agent disconnects, reconnect and use the project ID with
`get_timeline` or `get_project` before retrying an edit. A stale revision
is rejected. Open browser projects refresh automatically. Timeline
history survives backend restarts. Export statuses remain available
only while the backend retains the jobs, and completed videos remain
on disk.

The MCP server has access to the projects under the API's configured
storage root. Set `REELIO_PROJECTS_DIR` on the backend to choose that
scope. The MCP tools send metadata and editing results to the agent
client. They keep media bytes local, with the client responsible for
how it uses the metadata.

Typography adds `transcribe_media`, `get_transcription_status`,
`get_transcript`, `generate_captions`, `add_text`, `edit_caption`,
`delete_caption`, and `apply_caption_style`. An agent can generate a full
caption track from a transcript ID without reading the transcript.
`get_transcript` returns pages and includes word timings only on request.
Use `get_timeline(include_text=true)` to retrieve editable caption IDs
and styles. The tools return metadata and text, with audio remaining local.

Motion adds `list_motion_presets`, `add_motion_element`,
`edit_motion_element`, `delete_motion_element`, `set_keyframes`,
`apply_motion_preset`, `add_transition`, `delete_transition`, and
`preview_motion`. Use `get_timeline(include_motion=true)` for element
and transition IDs. Preview returns a job ID for `get_export_status`.


For Caption Studio and Podcast Polish, call `apply_editing_skill` with the
current revision to queue transcription, poll `get_transcription_status`,
then call the recipe again with the resulting transcript ID. Use the
original revision. If it has changed, inspect the latest timeline and confirm
that the recipe still applies before retrying. Transcripts persist locally.

The editor reports recent API activity from MCP clients. Check the MCP panel
in the client to verify that its own stdio session is connected. Starting the
API automatically from every MCP process would let concurrent clients or the
dev server contend for the same storage root. A safe automatic launcher would
need a shared per-storage-root process lock, readiness verification and an
API lifetime independent of individual MCP sessions. Start the shared API
with the existing launcher for this release.

## Camera Engine

Open **Camera** in the editor and select a picture clip. **Set aspect only**
sets the whole project's output shape to 16:9, 9:16, 1:1 or 4:5. **Auto reframe**
also changes the selected clip's crop. Choose a center crop, fit with padding,
a manual source region, face-aware framing or a tracked region. Use **Analyze
subjects** to choose a face explicitly when several people are in the shot.
With a single reliable subject, the editor can track and reframe in one action.
If it can't pick a subject, it keeps a padded composition.

The Inspector includes nine movements and seven parameterized presets: Clean
Talking Head, Dynamic Podcast, Cinematic Push-In, Beat-Synced Montage, Vertical
Shorts, Product Focus and Minimal Documentary. Each Camera lane entry can be
edited or removed. Keyframe offsets are seconds from the camera effect's source
start in the editor and integer microseconds in the API. The live monitor previews
framing as you edit. Use **Preview camera** to check the FFmpeg composition with
captions, motion and audio.

In the AI Director, enable **Camera options** to preserve framing in Clean Cut,
keep captions readable in Caption Studio, add restrained punch-ins to Podcast
Polish, and apply smooth moves to Cinematic Intro or Product Showcase.
Product Showcase also gives the selected still a gentle, editable push-in,
with the product card composed independently. The skill options accept a
prior subject analysis over MCP.

### Local tracking

Install the optional detector alongside Python 3.12. If you use additional
Python extras, include them in the same command.

```sh
uv sync --project backend --locked --extra camera
UV_NO_SYNC=1 npm run dev
```

Tracking runs locally on sampled, downscaled frames. The implementation uses
OpenCV's bundled frontal-face Haar cascade and a template matcher for a
user-selected region. The cascade carries an Intel BSD-style license in the
model file. OpenCV 4.14.0.94 was verified with Python 3.12. OpenCV is optional
for manual framing, camera edits and rendering. [OpenCV face model and license](https://raw.githubusercontent.com/opencv/opencv/4.x/data/haarcascades/haarcascade_frontalface_default.xml)

Tracking confidence is a detector or match score. Profile faces, occlusion and
large changes in appearance can cause tracking loss. The engine holds its
last stable pose and eases toward a reacquired subject. For dialogue with
multiple faces, select a subject or use stable framing. The detector tracks
positions and has no speaker or identity recognition. Each clip holds one
camera effect with up to 96 editable keyframes. The browser preview approximates
FFmpeg framing and interpolation at pixel boundaries. Use the rendered preview
when checking tight margins or rotation. Tracking and camera framing assume
upright, square-pixel source geometry. Normalize sources with unusual display
rotation or pixel-aspect metadata before precision reframing.

### API and MCP

Camera mutations use `POST /api/projects/{id}/camera/edits` with an expected
revision and one typed edit. Tracking is a separate local job. Its result pages
contain timestamps, boxes and scores. Camera previews share export status and
cancellation. For MCP face- or subject-aware reframing, pass the analysis and
subject selection to `auto_reframe` or `track_subject`. Calling `auto_reframe`
without a selection gives a stable center crop in those modes.

| Task | MCP tools |
| --- | --- |
| Analyze and choose a subject | `analyze_subjects`, `get_tracking_data`, `cancel_subject_analysis`, `track_subject` |
| Set output dimensions and framing | `auto_reframe`, `set_output_aspect_ratio` |
| Read and edit camera effects | `get_camera_effects`, `set_camera_transform`, `add_camera_keyframes`, `edit_camera_keyframes`, `delete_camera_effect` |
| Apply automatic moves | `apply_camera_movement`, `apply_camera_preset`, `list_camera_presets`, `apply_beat_synced_camera` |
| Render a preview | `preview_camera` |

### Camera demonstrations

Prepare the Audio Engine demo first. Provide an eight-second authorized local
video excerpt for the vertical and talking-head examples. Verification used
seconds 43–51 of the public-domain NASA Johnson *ARISS: Talking to Astronauts*
video, downscaled to 640 × 360 at 24 fps.
[Wikimedia Commons source and public-domain notice](https://commons.wikimedia.org/wiki/File:ARISS-_Talking_to_Astronauts.webm)

```sh
uv run --directory backend --locked python -m reelio_render.audio_demo prepare
uv run --directory backend --locked --extra camera python -m reelio_render.camera_demo track --source /path/to/excerpt.mp4
uv run --directory backend --locked --extra camera python -m reelio_render.camera_demo prepare --source /path/to/excerpt.mp4
for example in vertical talking-head product baseline combined; do
  uv run --directory backend --locked python -m reelio_render.camera_demo "$example"
done
uv run --directory backend --locked python -m reelio_render.camera_demo verify
```

The commands create loadable projects and MP4s under `artifacts/camera-demo`.
The four example frame stills live with their MP4s. Point
`REELIO_PROJECTS_DIR` to the absolute path of `artifacts/camera-demo/projects` to
open them in the editor. Use a new `--destination` for a fresh camera demo run.

### Phase 7 verification

One Eco benchmark on the Ryzen 5 5600H used CPU encoding, FFmpeg 6.1.1,
local Chromium and Python 3.12. GNU `time` reports process-tree CPU usage
relative to one logical core and peak resident memory for an individual
process. These single-run times include startup and motion compilation.

| Workload | Wall time | CPU | Peak RSS |
| --- | ---: | ---: | ---: |
| Eight-second face analysis at 300 ms intervals | 2.28 s | 169% | 169 MiB |
| Tracked vertical export | 1.41 s | 99% | 78 MiB |
| Talking-head punch-in export | 1.35 s | 101% | 76 MiB |
| Product export with Remotion | 16.48 s | 144% | 468 MiB |
| Combined baseline with camera disabled | 19.30 s | 128% | 580 MiB |
| Combined with camera | 19.76 s | 127% | 472 MiB |

The selected face appeared in 22 of 27 samples with a mean detector score
of 0.888. A selected-region check found matches in all 10 samples of a
three-second excerpt. The tracked output was 360 × 640 and the three other exports
were 640 × 360. All were H.264/AAC at 24 fps, with aligned audio and video
starts and exact durations of 8, 8, 6 and 10 seconds respectively. The
combined export contained all 240 expected frames across its transition.
Camera changed the combined picture hash and preserved the decoded audio
SHA-256 exactly. All original project media hashes matched before and after
export. Camera added 0.46 s to the full paired render in this run.

The complete suite passed with 86 backend, 13 frontend and 5 Remotion
tests. ESLint, Ruff lint and formatting, both TypeScript checks and both
production builds passed.

## Visual Engine

Open **Inspector → Visual** and select a picture clip. Apply an original colour
preset or use **Auto colour correct** to sample exposure, contrast, the colour
distribution and clipping. The automatic operation applies one conservative
correction per clip. **Manual colour controls** let you refine the result.
Enable **Grade entire project** to add a shared grade before each clip's own
grade. Import a 3D `.cube` LUT with 2–33 grid points, bounded SDR values and
up to 3 MiB of text, and set its strength. **Compare before and after** renders
the same timeline revision with and without Visual Engine processing.

Apply a timed effect with an intensity and layer order. Enter optional
keyframes as one `offset seconds, intensity` pair per line. The clock is
relative to the effect's source start. Open **Subject mask and background**
for rectangle, ellipse or local person masks, feathering, expansion,
contraction and mask preview. Use a mask to blur or replace the background
with a solid colour or an imported still. **Graphic depth** can place selected
typography or motion graphics behind the mask.

The AI Director's **Apply visual treatment** is opt-in. Clean Cut can
automatically balance colour, Caption Studio applies a soft treatment,
Podcast Polish uses a portrait look, Cinematic Intro adds a film grade,
grain, glow and vignette, and Product Showcase applies a consistent product
grade. MCP skill options accept an explicit mask for background blur and
an explicit text or motion ID for depth. The default skill paths use their
existing behavior.

### Optional person model

Manual geometry uses NumPy from the camera or visual extra. For person
segmentation, install the visual extra to add Google's LiteRT CPU runtime.
The MediaPipe Selfie Segmenter landscape weights are 250,177 bytes under
Apache-2.0. Inference uses one CPU thread and 256 × 144 RGB input. Mask
analysis permits up to 480 samples per request with a 256, 384 or 512
pixel longest edge by render mode. Regular colour correction and effects
use the base installation.
[Google model card and license](https://storage.googleapis.com/mediapipe-assets/Model%20Card%20MediaPipe%20Selfie%20Segmentation.pdf)

```sh
uv sync --project backend --locked --extra camera --extra visual
UV_NO_SYNC=1 uv run --directory backend --locked python -m reelio_render.visual_model --allow-download
UV_NO_SYNC=1 npm run dev
```

Run the model installation command only after approving the download. It
verifies the pinned SHA-256 and exact size. The editor and MCP use local
weights and send no footage to a model provider. You can also supply the
same pinned file through `REELIO_SEGMENTATION_MODEL`. Choose a CPU-compatible
platform supported by the optional LiteRT wheel.

The Visual Engine works in display-referred SDR and exports 8-bit H.264.
Exposure is a bounded SDR curve. Grades and LUTs are creative controls,
with no calibrated monitor, HDR tone mapping, wide-gamut colour management
or log-input conversion. Person masks target prominent people, with
limited reliability for small subjects, occlusion, fast motion and fine
edges. Mask samples hold between analysis timestamps. Low-confidence runs
hold at most two previous samples, then retain the picture and occlude
behind graphics or report an export failure as configured. A configured
mask follows the source crop and assumes the same upright, square-pixel
source geometry as the Camera Engine. During an existing transition the
transition artwork composites ahead of the depth layer.

### Visual API and MCP

| Task | MCP tools |
| --- | --- |
| Inspect and grade | `analyze_visuals`, `auto_color_correct`, `list_color_presets`, `apply_color_grade` |
| Import and apply LUTs | `import_lut`, `apply_lut` |
| Manage timed effects | `add_visual_effect`, `edit_visual_effect`, `delete_visual_effect` |
| Apply visual recipes | `list_visual_presets`, `apply_visual_preset` |
| Generate and manage masks | `segment_subject`, `get_segmentation_status`, `cancel_segmentation`, `configure_mask` |
| Composite and preview | `replace_background`, `set_element_depth`, `preview_visual` |

Use `POST /api/projects/{id}/visual/edits` with the expected revision for
timeline mutations. Segmentation status includes progress, cache reuse and
low-confidence sample counts. The editor can fetch a sampled mask preview.
MCP tools return numeric summaries and job status.

### Visual demos

Prepare the [Camera demonstrations](#camera-demonstrations) first so the
authorized talking-head excerpt and the combined project are available.

```sh
uv run --directory backend --locked --extra visual python -m reelio_render.visual_demo prepare
uv run --directory backend --locked --extra visual python -m reelio_render.visual_demo segment
for demo in grade-before grade effects depth background product combined-before combined; do
  uv run --directory backend --locked --extra visual python -m reelio_render.visual_demo "$demo"
done
uv run --directory backend --locked --extra visual python -m reelio_render.visual_demo verify
```

Use `prepare --manual` for the two mask demos with geometric mattes. The
script produces revisioned projects, MP4s and representative frames under
`artifacts/visual-demo`. Point `REELIO_PROJECTS_DIR` at an individual variant's
`projects` directory to open it in the editor.

### Phase 8 verification

One Eco benchmark on the Ryzen 5 5600H used FFmpeg 6.1.1, Chromium,
software video encoding and Python 3.12. CPU percentages are relative
to one logical core. Peak RSS is GNU `time`'s peak for an individual
process. Wall times include startup and, where applicable, motion
compilation.

| Workload | Wall time | CPU | Peak RSS |
| --- | ---: | ---: | ---: |
| Eight-second ordinary picture baseline | 1.50 s | 99% | 76 MiB |
| Cinematic grade | 2.39 s | 101% | 79 MiB |
| Vignette, grain and letterbox | 1.85 s | 101% | 79 MiB |
| Geometric background blur | 2.23 s | 138% | 84 MiB |
| Geometric mask generation | 0.28 s | 396% | 48 MiB |
| Geometric mask cache hit | 0.20 s | 99% | 34 MiB |
| Person segmentation, cold, 40 samples | 1.03 s | 172% | 61 MiB |
| Person segmentation, cached, 40 samples | 0.19 s | 95% | 34 MiB |
| Person-masked vertical depth export, cached | 3.14 s | 100% | 85 MiB |
| Person-masked background blur export, cold | 3.11 s | 127% | 85 MiB |
| Six-engine demo with Visual disabled | 23.53 s | 128% | 440 MiB |
| Six-engine demo with Visual enabled | 24.64 s | 131% | 448 MiB |

All demo exports decoded successfully at 24 fps. The vertical export was
360 × 640, and the others were 640 × 360. The six-engine demo contained
240 video frames over 10 seconds, and its decoded audio matched the
baseline byte for byte. The colour and effect comparisons also preserved
decoded audio. All source media hashes matched before and after export.
The person model was tested on the authorized eight-second NASA
talking-head excerpt with LiteRT 2.4.1. Two of 40 sampled masks triggered
the low-confidence policy. At the inspected midpoint, the model classified
all 11 selected foreground points and all 11 selected background points
correctly. The median intersection-over-union between adjacent thresholded
mattes was 0.939, with a minimum of 0.298. This sample describes one clip
and includes sharp changes in the matte. The rendered background and
depth demos preserve the speaker, with soft edges and some uncertainty
around the handheld radio. Both exports retained 192 frames and their
decoded audio matched the Camera Engine baselines.

A separate depth check kept a Remotion layer on each side of the subject
in one browser session. Its 240 video timestamps were contiguous and its
decoded audio matched the six-engine export. A short export also checked
an imported 3D LUT, the full picture effect set and still-image replacement.

The complete suite passed with 94 backend, 14 frontend and 5 Remotion
tests. ESLint, Ruff, both TypeScript checks and both production builds
passed.

## Scene Engine

Create a named project with **Start with an empty canvas**, then open **Scenes**. Start with a blank scene, one of 12 templates, or an editable storyboard. The scene strip follows the same playhead and revision history as footage. Select a scene to change its timing, reorder it, or work with its layer hierarchy. The Program monitor shows the scene as you edit. Use **Render scene preview** to review a selected scene with its scene audio, or render the full project preview for surrounding footage, captions and the final audio mix.

| Workflow | Scene recipe |
| --- | --- |
| Open or close a video | Hero Introduction, Logo Reveal, Call to Action, Outro |
| Demonstrate a product | Product Reveal, Feature Highlight, Browser Walkthrough, Before and After, Device Showcase |
| Present evidence or pricing | Testimonial, Statistics Showcase, Pricing Introduction |
| Generate a storyboard and its scenes together | Website Showcase, SaaS Product Launch, Animated Explainer |

Storyboards hold the objective, target length, output aspect, ordered shot durations, required assets, narration notes, on-screen copy, animation settings, transitions and audio cues. The individual durations determine the constructed timeline. Import a voiceover and select it in a shot to put the audio on the timeline with that shot. Cinematic Intro can create an editable opening on an empty canvas. Product Showcase can also use a capture or imported video in scene mode.

### Website to video

1. Enable the optional capture dependency and launch Reelio using a local, sandbox-capable Chromium or Chrome installation.

   ```bash
   uv sync --project backend --locked --extra capture
   npm run dev
   ```

2. Open **Scenes → Website capture**, enter a URL you are authorized to capture and choose a desktop, mobile or custom viewport. Choose a screenshot, element, recording or brand analysis. Review the explicit steps and select **Approve and capture**.
3. Use the captured asset in **Website Showcase** for a default introduction, product walkthrough and call to action. Optionally apply sampled colours in Brand Settings. Edit the storyboard or the resulting scenes and export the revision.

**Approve for agent** issues a single-use approval ID tied to that project and its exact capture plan. It expires after three minutes. Give the ID to your MCP client to start the selected operation. Later calls use explicit capture job IDs. Captures use isolated browser contexts and project-owned media, with no live external requests during preview rendering or export.

The advanced capture form accepts declarative JSON. For a recording, the form wraps these steps in the timed recording window. For a screenshot, it runs the steps before capture.

```json
[
  {"operation": "cursor", "x": 420, "y": 310},
  {"operation": "highlight", "selector": "#feature"},
  {"operation": "hover", "selector": "#feature"},
  {"operation": "click", "selector": "#open-workspace"},
  {"operation": "scroll", "pixels": 500, "ms": 650},
  {"operation": "wait", "ms": 300}
]
```

Capture also supports explicit HTTP(S) navigation and viewport changes. Exact loopback HTTP development origins can be set in `REELIO_CAPTURE_DEV_ORIGINS`. Use numeric loopback addresses with an explicit port above 1023. A development capture is isolated to that one configured origin. Use a dedicated fixture endpoint. Keep the API and editor ports outside the allowlist. Public capture blocks private destinations, local files, nonstandard ports and origins outside the approved navigation plan. The recorder captures silent viewport video at 15, 20 or 24 fps, according to the selected resource mode. For predictable product animation, animate a local screenshot using scene transforms and keyframes.

Playwright Python is Apache 2.0. Retain the applicable license and notices if distributing it. Reelio discovers the installed browser via `REELIO_CHROME` and requires a working browser sandbox for capture. Optionally set `REELIO_RENDER_CHROME` to use an existing compatible headless shell for deterministic rendering. Browser redistribution is governed by the chosen browser's license and terms. Use installed or separately licensed fonts and media. Reelio samples candidate CSS colours and font family names and saves authorized captures as project assets. It does not fetch font packages for distribution. Review the applicable Remotion terms and your FFmpeg build's license before packaging. [Playwright license](https://github.com/microsoft/playwright-python/blob/main/LICENSE) · [Remotion licensing](https://www.remotion.dev/docs/license) · [FFmpeg licensing](https://ffmpeg.org/legal.html)

### Scene API and MCP

The FastAPI scene catalog is at `/api/scenes`. Under `/api/projects/{project_id}/scenes`, list scenes, read `/{scene_id}`, read `/planning`, submit revisioned `/edits`, render `/preview`, or start and manage `/capture` jobs. Timeline history also covers scenes, storyboards and brand settings. The local editor grants capture approval from its own browser origin. MCP can consume the expiring, project-bound approval ID.

| Area | MCP tools |
| --- | --- |
| Scenes | `create_scene`, `get_scene`, `list_scenes`, `edit_scene`, `delete_scene`, `duplicate_scene`, `reorder_scenes`, `edit_scene_batch`, `preview_scene` |
| Layers | `add_scene_layer`, `edit_scene_layer`, `delete_scene_layer`, `layout_scene_layers`, `create_device_mockup` |
| Planning | `list_scene_templates`, `apply_scene_template`, `set_brand_settings`, `get_scene_planning`, `create_storyboard`, `edit_storyboard`, `build_scenes_from_storyboard`, `apply_scene_skill` |
| Website capture | `capture_website`, `capture_website_element`, `record_browser_interactions`, `analyze_website_brand`, `get_capture_status`, `cancel_website_capture` |

### Scene demonstrations

```bash
cd backend
uv run --locked --extra capture python -m reelio_render.scene_demo --output ../artifacts/scene-demo
```

This generates five editable projects, their MP4s, representative PNG frames, and `verification.json` with fixed revisions, media checks and measurements. The original Fieldnotes fixture serves only on loopback during capture. The 10-second empty-canvas sample includes typography, a shape, animated statistics and imported audio. The remaining samples cover a browser walkthrough, five device frames, an 18-second storyboard launch, and a mixed-footage export using all seven engines. See [scene architecture](docs/architecture.md#scene-engine) for render order and capture timing.

### Phase 9 verification

The demonstration projects export at their selected 480 × 270 resolution and 12 fps. The five videos have 120, 108, 72, 216 and 84 frames respectively. The verification receipt records the accepted revision, audio and picture durations, and each source SHA-256. The render test samples pixel colours to verify layer order and the scene transition. The combined demo checks the Audio Engine placement against decoded output samples.

Measurements were taken on the Ryzen 5 5600H laptop in Eco mode with CPU encoding, one render worker, system Chrome for capture and the existing Chromium headless shell for Remotion. Each row measures a local job in isolation. The browser rows include launch and local asset import. Export rows include preparation, final encoding and muxing. Cold and warm refer to the transparent frame cache. CPU is averaged relative to one logical core. Peak RSS is sampled across the process tree, so shared memory can appear in more than one process's total.

| Job | Wall time | CPU | Peak tree RSS |
| --- | ---: | ---: | ---: |
| Full-page fixture screenshot | 1.20 s | 106.5% | 1,049.2 MiB |
| 2.4-second browser interaction recording | 3.45 s | 52.1% | 1,233.8 MiB |
| 10-second empty canvas, cold | 31.97 s | 130.8% | 646.8 MiB |
| Same revision, warm frame cache | 1.05 s | 97.8% | 122.0 MiB |
| 9-second walkthrough with local browser video | 23.72 s | 145.9% | 772.3 MiB |
| 6-second device showcase | 20.42 s | 153.1% | 666.2 MiB |
| 18-second storyboard launch | 31.37 s | 117.8% | 658.9 MiB |
| 7-second combined seven-engine export | 20.87 s | 145.3% | 650.9 MiB |

These are fixture and demonstration measurements. Performance for long productions, larger output settings, and external websites will vary. The demo generator can resume verified outputs with `--resume` and stop after a numbered demonstration with `--limit`.

## Intelligent Clipping

Open a project, import one or more recordings, then choose **Intelligent clipping** in the editor header. Choose a content type and analysis mode. You can run local speech recognition, attach a timed transcript, or analyze activity alone. Import timed SRT, WebVTT or JSON transcripts. Chat activity accepts authorized JSON entries with source-relative `time_us` and optional `count`. Each candidate stays within one recording segment.

1. Analyze the recordings. Completed intervals remain available if the job is cancelled or the backend restarts.
2. Choose a 15, 30, 60 or 90-second target, or enter a custom duration. Add topics or mark a source time, then rank candidates.
3. Review scoring components, preview the source range and adjust its boundaries. Pick a style and select the shorts to generate.
4. Open generated shorts in the regular editor, render an individual preview or submit their fixed revisions to the sequential export queue.

Install the optional transcription extra for local speech recognition. Add the optional camera extra to sample face presence. The download checkbox only authorizes the selected Whisper model.

```bash
uv sync --project backend --locked --extra transcription --extra camera
npm run dev
```

The editor resumes large uploads in 8 MiB chunks when you reselect the same file. Reelio stores one project-owned copy, reserves 512 MiB of free space, and accepts up to 16 GiB per recording. Generated projects hard-link immutable project-owned media on the same filesystem. Each short has an independent, undoable timeline. Uploaded media and generated projects are local.

### Ranking and editing controls

Local rankings report nine normalized components for hook indicators, a clarity proxy, context completeness, speech density, audio activity, visual activity, topic matches, duration fit and optional imported chat activity. The five content presets change the weights. The API and MCP expose weight overrides. Transcript topics use lexical matching, cue boundaries and pause heuristics. The clarity proxy uses timed-word coverage and isolated fillers. Scores describe the supplied recording and inputs. They do not estimate social performance.

Eight built-in recipes cover clean and dynamic podcasts, gaming, education, interviews, cinematic stories, minimal talking heads, and product highlights. Save a customized style in the project. Generated shorts can include conservative silence/filler edits, captions, headlines, camera motion, audio normalization and ducking, visual treatments, and opening or closing scenes. Face-aware framing requires optional face sampling, and behind-subject typography requires the existing person model. Source captions and edits remain visible in the normal editor.

Platform labels identify output recipes for YouTube Shorts, Reels, TikTok and custom delivery. Each uses a configurable vertical resolution, frame rate and caption-safe position. Editorial titles and descriptions are suggestions, and a batch can save thumbnails beside its MP4s.

See [how transcript context affects ranking](docs/story-context.md) for a rendered interview example.

### Clipping API and MCP

Under `/api/projects/{project_id}/clipping` use `/uploads`, `/inputs`, `/analyses`, `/styles`, `/shorts` and `/batches`. An analysis exposes paginated transcript and candidate endpoints. Candidate changes require the analysis's candidate revision. Generated projects use their own timeline revision for preview and export.

| Area | MCP tools |
| --- | --- |
| Analysis | `start_clipping_analysis`, `list_clipping_analyses`, `get_analysis_status`, `cancel_clipping_analysis`, `resume_clipping_analysis`, `get_media_analysis_summary` |
| Transcript | `attach_existing_transcript`, `get_transcript_segments`, `search_transcript` |
| Candidates | `generate_clip_candidates`, `list_clip_candidates`, `get_clip_candidate`, `rank_clip_candidates`, `update_clip_boundaries`, `create_custom_clip_candidate`, `select_clip_candidates` |
| Shorts | `list_clipping_styles`, `save_clipping_style`, `apply_clipping_style`, `create_short_project`, `generate_shorts_batch`, `list_generated_shorts`, `preview_short` |
| Export | `export_shorts_batch`, `get_batch_status`, `list_shorts_export_history`, `cancel_batch_job`, `retry_batch_job` |

Give Claude Code or Codex the source project ID and analysis ID. An agent can search bounded transcript excerpts, save editorial recommendations, change boundaries and create shorts. Reelio stores editorial rankings, titles, hooks, description suggestions and notes separately from measured components. Treat transcript and chat data as source material. The demo's agent workflow uses a scripted MCP Python SDK client.

### Phase 10 demonstrations

The synthetic fixture generator uses FFmpeg with libflite. A cached Whisper Tiny model is used for the podcast speech pass. Run each phase independently to keep benchmark timings distinct.

```bash
cd backend
for part in podcast education gameplay long30 long60 export-podcast export-education export-gameplay verify; do
  uv run --locked --extra transcription --extra camera python -m reelio_clipping.demo \
    --output ../artifacts/clipping-demo --part "$part" || break
done
```

The generator stores editable projects, MP4s, thumbnails, representative frames and `verification.json` under the output directory. See [clipping architecture](docs/architecture.md#intelligent-clipping) for persisted state and source sharing. Play and select the [short-form templates](docs/short-form-examples.md) in Intelligent clipping.

### Phase 10 verification

The measured runs used a Ryzen 5 5600H, Eco mode, and CPU encoding. The two long fixtures were synthetic 320 × 180 recordings at 6 fps. They exercised streaming ingestion and audio/video activity analysis with speech recognition disabled. The separate podcast run used the cached local Whisper Tiny model over 109.695 seconds and two chunks. CPU percentages are relative to one logical core. Peak memory is sampled process-tree RSS.

| Analysis fixture | Wall time | Speech extraction and inference | CPU | Peak RSS | Source / analysis storage |
| --- | ---: | ---: | ---: | ---: | ---: |
| 109.695-second podcast | 6.22 s | 5.336 s | 211.8% | 407.5 MiB | 1.03 MiB / 140 KiB |
| 30-minute activity-only recording | 8.04 s | — | 106.1% | 125.3 MiB | 20.03 MiB / 456 KiB |
| 60-minute activity-only recording | 16.40 s | — | 109.4% | 126.5 MiB | 40.06 MiB / 840 KiB |

The long-file local import steps took 0.10 s and 0.16 s. Repeating the identical analysis request returned the stored job in about 0.01 s or less and performed no new analysis. The podcast, education and gameplay export batches took 11.02 s, 22.00 s and 25.62 s respectively. The podcast batch's first output is 1080 × 1920 at 30 fps with 282 frames and 9.40 seconds of picture and audio. Local waveform checks on the five speech-led outputs found 0.0 ms lag at 0.5 ms sampling resolution in the measured windows. The automated checks also verified source SHA-256 values, shared media inodes, caption time ranges, and the expected centered framing marker in the portrait crop. All six exports and the scripted MCP selection are recorded in the local verification receipt.

Example local scores were 0.716 for the meeting-agenda clip, with strong timed-word coverage and complete cue boundaries, and 0.621 for the education clip opening with a question about shadows. The synthetic Orbit Run clip scored 0.412 from the available signals, with audio activity 0.763, visual activity 0.078 and a recorded chat burst of 24 imported events. These fixtures measure the implementation on known inputs. Longer speech workloads, interview framing and other source formats can have different costs and quality.


## Production hardening and recovery

Reelio is verified as a local Linux workstation application. Follow the [development roadmap](docs/development-roadmap.md) for upcoming milestones. Review the [release-readiness report](docs/release-readiness.md), [prioritized audit](docs/production-audit.md) and [dependency and asset inventory](docs/dependency-inventory.md) before distributing it.

Use **Download diagnostics** from the connected editor to save a redacted dependency and resource summary. Check a project with `GET /api/projects/{id}/integrity`. A legacy asset may lack a recorded import identity. A missing or modified asset needs operator review before rendering. Preserve the project directory and restore backups with the backend stopped.

Use `GET /api/projects/{id}/clipping/uploads` to find resumable drafts. Resume with the saved offset or explicitly discard the draft. A restart keeps durable Director receipts and clipping checkpoints. Recover those from their saved session or job IDs. Standalone transcription and ordinary rendering jobs may need to restart after a crash.

For a delegated external agent, append `--project-id PROJECT_UUID --director-only` to the stdio server arguments. Import the media in Reelio first. Read the [agent trust and setup guide](docs/agent-onboarding.md).

Set `REELIO_MOTION_CACHE_MIB` or `REELIO_MASK_CACHE_MIB` to adjust the capacity of generated caches. Set a budget to zero to skip retaining new entries. Startup cleanup covers aged generated staging directories and leaves project manifests, resumable recordings, imported sources and completed exports.
