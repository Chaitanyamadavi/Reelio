# Canvas, framing and multiple deliveries

## Reframe an edit

Choose a rectangle above the program monitor. The highlighted button shows the saved or pending aspect. Use **Canvas controls** (the size button) to select a resolution, or **Custom** to enter both dimensions. The canvas is shared by the whole project. It does not change source files, cuts or the playhead.

| Button | 720 short edge | 1080 short edge |
| --- | --- | --- |
| 9:16 | 720 × 1280 | 1080 × 1920 |
| 16:9 | 1280 × 720 | 1920 × 1080 |
| 1:1 | 720 × 720 | 1080 × 1080 |
| 4:5 | 720 × 900 | 1080 × 1350 |
| 2:3 | 720 × 1080 | 1080 × 1620 |
| 3:2 | 1080 × 720 | 1620 × 1080 |
| 4:3 | 960 × 720 | 1440 × 1080 |
| 21:9 | 1680 × 720 | 2520 × 1080 |

**Original** follows the first video on the primary track in playback order, using its upright dimensions after rotation. An empty or scene-only project uses the project resolution. Native output is bounded to even dimensions and the UHD pixel budget. **Custom** accepts even sides between 16 and 3840 pixels, up to 8,294,400 pixels total.

### Choose the picture inside the canvas

- **Auto · template** follows the existing camera, background and layout. Choose this to return to an authored composition.
- **Fit** shows the whole picture at its base scale. Intentional animated zooms can still move the picture. Unused space defaults to black. In **Background**, select a preset or **Black**, then choose a color, gradient, imported image, still, custom video, mirrored video, Dynamic Blur or Dynamic Fill. The last two reuse the same source frames. The background contributes no extra audio.
- **Fill** covers the canvas with a centered crop. **Smart Crop** uses the existing local face and action analysis. Tracking can take time on first use. Weak evidence gives a centered crop. Choosing another ratio can reuse the saved source-relative path.
- **Manual** starts from Fit. Drag the video or scroll over it to zoom. The controls also offer scale, X and Y, Center and Reset framing. At this setting the canvas controls own foreground placement. The background panel still controls the backdrop and decorations.
- **Stretch** explicitly changes proportions. It is opt-in.

For one clip, put the playhead over it and enable **Frame current clip only**. Changing the ratio still affects the entire project. A clip override takes precedence over the project mode. Reset framing with the checkbox selected to remove it. Splitting preserves the override on both halves. A split-screen template keeps both panes, stacked on tall canvases and side by side on wide or square canvases.

Adjustments appear immediately. Reelio groups successive adjustments to the same target over 300 ms and saves through the existing revision and undo history. Wait for the save to finish before leaving the editor. **Safe-area guides** show an outer inset and a tighter social overlay area. These are planning guides, excluded from output.

### Generate Shorts and templates

1. Choose a category or template, then select an aspect and fitting mode in setup. You can also start with the template defaults.
2. In results, choose a short and click an aspect or **Live framing**. The live monitor uses the source timeline, with proxy playback available. Switching sizes here does not queue renders. Use **Apply ratio to all** to copy the current canvas, including resolution and fitting mode, to the other drafts. Each draft keeps its own edits, background and template.
3. Use **Rendered comparison** to check processing such as transitions, grading, animated typography and the mixed soundtrack. Live framing is a geometry preview. For final timing and effects, review the rendered preview. Opening the manual editor is optional.
4. Select **Export canvas** for a draft with an explicit canvas, or **Export multiple aspect ratios** for several files. The latter is also in the editor export panel. Check the formats, start the queue and download each MP4. Keep the panel open for the queue. It submits one Eco job at a time against the same revision and stops on cancellation, failure or a stale revision. The chosen project canvas remains unchanged.

## Implementation and automation

`reelio_core.canvas` resolves delivery geometry. Optional `timeline.canvas` takes precedence over legacy background, production and camera sizing. Older projects retain their previous behavior until a canvas is set. `clip.framing` overrides the project framing. An optional `clip.subject_path` stores tracking separately from authored camera effects. The browser uses the matching functions in `frontend/src/lib/canvas.ts` for the program monitor, templates, Shorts and export labels.

Positions are offsets from the center, measured in fractions of the output width and height. Values run from −1 to 1, positive right and down. Scale runs from 0.1 to 5 relative to Fit. Manual geometry rounds to even pixels. FFmpeg crops the visible part before scaling large zooms and splits decoded frames for synchronized backgrounds. Captions and graphics use relative positions. Showcase windows reserve heading space. Remotion scenes reflow normalized layers in the delivery snapshot without modifying the original scene design.

### API and MCP

Read the current revision with `get_camera_effects`. Supply a clip ID to inspect its framing. Call `set_video_canvas` with the project UUID, revision and a `change` object. The equivalent HTTP request is `POST /api/projects/{project_id}/camera/edits`.

```json
{
  "revision": 7,
  "edit": {
    "operation": "canvas",
    "change": {
      "canvas": {"aspect": "4:5", "edge": 720, "framing": {"mode": "fit"}},
      "background": {"mode": "blur", "blur": 42, "opacity": 0.8}
    }
  }
}
```

For subsequent changes use the returned revision and a new change object.

- Use `{"framing":{"mode":"smart"}}` to track the subject on the current canvas.
- Use `{"clip_id":"<clip UUID>","framing":{"mode":"manual","scale":1.2,"x":0.1,"y":0}}` to place one clip.
- Use `{"clip_id":"<clip UUID>","reset":true}` to remove that override, or `{"reset":true}` to reset project framing. Use `{"clear_background":true}` to remove the background.
- Use `{"canvas":{"aspect":"custom","width":960,"height":540}}` for exact dimensions. Supply the full framing object to preserve a specific transform when replacing a canvas.

For a single delivery, `POST /api/projects/{project_id}/exports` accepts an optional `canvas` beside `revision` and `mode`. For generated drafts, supply `plan.canvas` at generation or `look.canvas` with the draft IDs and revisions in the existing template batch endpoint.

Ask the AI Director for a specific treatment, for example “Fit this into a 4:5 canvas at 720 × 900 with a blurred background” or “Zoom the second shot to 125% and move it right by 10%.” The agent returns structured settings. Reelio compiles a validated plan and keeps its edit and export checkpoints. An external MCP client can also use `export_aspect_ratios` with a project UUID, revision, unique request UUID and one to twelve full canvases, for example `[{"aspect":"9:16","edge":720,"framing":{"mode":"smart"}},{"aspect":"1:1","edge":1080,"framing":{"mode":"fit"}}]`. The workflow pairs each preview with a matching final export. Poll `get_workflow`, review the previews and approve final exports in the editor. Reuse the request UUID when retrying the same submission.

## Verification

From a development checkout with the API environment, frontend dependencies, Chrome, Playwright, FFmpeg and FFprobe available, run the following commands.

```sh
(cd backend && .venv/bin/python -m pytest -q)
npm run build
npm run lint --workspace frontend
npm test --workspace frontend -- --maxWorkers=1
backend/.venv/bin/python scripts/verify_canvas.py
```

The browser check uses an isolated project and the repository's 24 fps video. It compares a decoded browser frame using its displayed bounds against the exported frame covering the same timestamp, verifies both delivery dimensions with FFprobe, and checks live framing and batch updates on two generated drafts. Backend coverage includes fractional-rate audio/video, rotation, fitting modes, split inheritance, revision conflicts, history, templates, scene geometry and two approved MCP exports.
