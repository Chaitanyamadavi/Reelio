# Advanced automated editing

Start with **Ready-to-Go Templates** for a whole recording or **Generate Shorts** for ranked highlights. Choose a local video and a template. Choose **Editing intensity** to enable a recipe. **Template defaults** keeps the previous template behavior. For highlights, **Cut pacing** independently controls pause removal.

| Intensity | Timing and camera | Finishing |
| --- | --- | --- |
| Minimal | Template camera, no added beat cuts or ramps | Caption fades, no added sound effects |
| Balanced | Moderate beat spacing, subject tracking, 1.10× accents | Contextual transitions, light shake, pop captions |
| Aggressive | Closer beats, 1.23× accents, stronger slow motion | Stronger shake, slide captions and audio accents |
| Cinematic | Wider spacing, 1.07× accents and slower peaks | Cinematic grade, stabilization, longer transitions and caption fades |

Add an optional **Soundtrack**. Under **Timing, motion and sound**, override the defaults for cuts, speed, transitions, caption animation, stabilization, sound effects and ducking. Provide timed subtitles for immediate dialogue protection and captions. You can also generate captions locally on selected clips later.

**Create video** or **Generate Shorts** runs analysis, writes editable timelines and queues previews. Scrub or play both views together. **Listen to source audio** switches between the two mixes. The comparison shows the same selected footage with effects removed. **Show horizontal preview** switches to the alternative layout. Use **Download** or **Download All** directly. **Open in Editor** is optional.

**Change Template**, **Apply Template to Selected** and **Apply Template to All** reuse the same compiler as the editor. Each project has its own revision and undo history. Undoing the first recipe restores the retained source cut. Undoing an edit to an existing timeline restores the previous revision's content. Original files are untouched.

## EditRecipe v1

The authoritative [Pydantic schema](../backend/reelio_core/recipe.py) rejects unknown fields and unsupported versions. Omitted controls inherit the intensity defaults. The resolved recipe is stored in `timeline.production.recipe`. This example can be passed to the MCP tool `validate_edit_recipe` as its `recipe` argument.

```json
{
  "schema_version": 1,
  "intensity": "balanced",
  "beat_sync": true,
  "transitions": "context",
  "speed": "auto",
  "tracking": "auto",
  "zoom": 1.12,
  "shake": 0.2,
  "grade": "cinematic",
  "stabilize": true,
  "typography": "pop",
  "sound_effects": true,
  "ducking": true,
  "background": "blur"
}
```

| Field | Accepted values |
| --- | --- |
| intensity | minimal, balanced, aggressive, cinematic |
| beat_sync, stabilize, sound_effects, ducking | Boolean |
| music_id | Imported asset UUID with audio, or null |
| transitions | context, off, crossfade, wipe, scale, fade_through_colour |
| speed | off, auto, slow_motion |
| tracking | template, auto, face, action, center |
| zoom, shake | 1–1.5 and 0–1 respectively |
| grade | Existing Reelio color preset |
| typography | template, fade, pop, slide, reveal |
| background | template, blur, fill, crop |

Use `apply_edit_recipe(project_id, revision, recipe, template_id)` to edit a project. The template ID is optional. Omitting it retains the current template or uses clean-captions. `automate_video` takes `request.plan.recipe` and `apply_short_templates` takes `request.look.recipe`. Provide the current revision for each target. Refresh the timeline on revision conflict. Music IDs must belong to the relevant project. Dedicated compositions such as facecam own their layout.

The equivalent HTTP routes under `/api/projects/{project_id}/clipping` are `PUT /template`, `POST /whole` and `PUT /templates`. Send `before: true` with a short preview request for the source comparison. This uses a separate preview cache key and leaves the saved revision untouched.

## Timing and local resources

- Cached picture and audio measurements drive camera targets, impacts and transitions. Auto tracking prefers detected faces and uses motion or center when the optional OpenCV detector is unavailable.
- Recurring onsets in the linked music or source drive up to 12 additional cuts. A cut changes the camera treatment while preserving the selected source interval. Without suitable beats, measured scene changes can supply joins. Existing multi-clip timelines retain their cuts when restyled.
- Each eligible action shot gets at most one speed envelope. A short acceleration balances the slowdown so the peak and both edges stay on the source clock. FFmpeg applies matching pitch-preserving audio timing. Timed dialogue, detected speakers and synchronized facecam constrain retiming. A trim that removes part of an envelope disables it.
- The camera, grade, caption, transition and audio engines produce normal timeline data. Recipe-specific speed envelopes use source microseconds and beat positions use timeline microseconds. Stabilization runs before the foreground and background split. The same decoded picture feeds both layers.
- Start with 720p on limited hardware. The preview queue renders one proxy at a time. Short color fades run directly in FFmpeg. With the optional OpenCV camera package installed, simple transitions use one edge image at a time up to 1080p and 384 transition frames. Complex motion layers and longer sequences use the existing local Remotion renderer. Cinematic stabilization and animated overlays cost more CPU time. No external media transmission is required.

## Reproduce the checks

From the repository root with the development dependencies, FFmpeg, Chrome and Playwright available, run

```sh
npm run build
backend/.venv/bin/python -m pytest backend/tests/test_edit_recipe.py
backend/.venv/bin/python scripts/verify_advanced_editing.py
```

The browser check uses disposable projects. It measures playback alignment, checks timeline edits and undo/redo, downloads individual and batch exports, probes the streams and decodes a cinematic export of the bundled recording.

### Local verification

Tested on an AMD Ryzen 5 5600H with a 4 GiB GeForce GTX 1650. The input was the bundled `clean-cut-before.mp4` recording, 640×360 at 24 fps for seven seconds. Both runs used Classic Blur, Cinematic intensity, one scene crossfade, the Eco profile and 720×1280 output. The final H.264 encoder was explicitly selected for each measurement.

| Encoder | Preparation | Render | Peak process RSS |
| --- | ---: | ---: | ---: |
| GTX 1650 NVENC | 0.64 s | 9.63 s | 210 MiB |
| CPU libx264 | 0.58 s | 11.77 s | 194 MiB |

These are single runs on a shared workstation. Render times exclude import, browser startup and preparation. RSS is the maximum reported by GNU time for the command, excluding GPU memory and without summing concurrent processes.

FFprobe measured 168 video frames at 24 fps and one AAC stream for each export. Both tracks lasted 7.000 seconds in both files. FFmpeg decoded both outputs without errors. A one-frame-per-second visual sample showed the foreground and matching blurred background. The NVENC output had no detected black intervals of at least 150 ms or frozen intervals of at least 500 ms.

A separate nine-second test used a soundtrack with half-second pulses and timed subtitles. The Aggressive edit cut at 2, 4, 6 and 8 seconds and delivered 216 frames. The browser test also switched two generated highlights from Balanced to Minimal with Dynamic Fill, preserved their cuts and downloaded the MP4s in a ZIP.
