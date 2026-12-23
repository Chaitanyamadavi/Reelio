# Generation studio

Choose **Home → Create Video**, then choose a workflow. From an open project use **Generate video**. The studio also opens at `/#generate`. Pick an existing project to use its library and timeline, or start a new landscape, square or portrait production. Importing the first visual or submitting a new board creates the project.

## Make a video

For an offline example, select **Text to video**, type a short headline and set the duration. Choose **Add scene**, switch the second workflow to **Product ad**, import a photo and enter a call to action. Under **Scene continuity and visual reference**, choose an accent and optionally import a logo. Generate the storyboard and play each result. Choose **Add to timeline**, then **Edit timeline** or **Export timeline**. Export includes any existing timeline content. No intermediate download is needed.

| Workflow | Local motion graphics | Compatible model input |
| --- | --- | --- |
| Text to video | Animated literal headline on a moving gradient | Text |
| Image to video | Push, pull, pan or hold a still | Image |
| Video stylization | Cinematic, monochrome, saturated or ink treatment | Silent video window. Original soundtrack is applied locally |
| Screenshot animation | Animated screen panel | Image |
| Product ad | Floating product panel and headline | Text, image or video |
| Website or app promo | Framed screenshot or screen recording with a caption | Text, image or video |
| Cinematic intro and outro | Timed title reveals and fades | Text, image or video |
| Generate background | Animated gradient based on the accent and direction | Text |
| Replace background | Color key over a local image, video or gradient | Generate the plate from text and composite the foreground locally |

Local motion graphics are deterministic FFmpeg treatments. Use short display copy of up to four lines. Model generation requires a provisioned graph. Screen workflows use supplied visuals and do not visit websites. Background replacement requires a reasonably uniform key color. **Manual** accepts an existing finished video for any scene. It skips inference and uses the notes as production metadata.

Use **Plan a longer production** for a local first pass. For example, enter “12 seconds, three scenes about headphones. Show the controls. End with the case.” Check the text and source windows before submission. The planner uses the first method and visual, splits the brief with Reelio's existing rules and drafts up to 12 scenes. You can manually order up to 30 scenes of 1–30 whole seconds each. Each scene can have a different method.

The shared description and accent go into model prompts. A graph can use the shared seed plus the scene variation and an optional shared reference image. Motion graphics use that image as a corner mark. Manual footage retains its own composition. Continuity depends on the graph and footage. It cannot guarantee subject identity.

## Jobs and revisions

Reelio schedules scenes independently, one media worker at a time. The workflow journal records the submitted board, progress, attempts and takes. Reload a submitted run or select it in **Generation history**. Unsaved changes are local to the view. **Pause** lets active work finish. **Resume** keeps completed takes. Local jobs retry transient failures once. A new remote attempt requires another approval. Cancellation stops local processing and requests deletion of a queued server job. A server already running inference may finish, retain data or charge for the request.

**Regenerate scene** creates a new run and reuses the verified, unchanged takes. Change shared settings using **Generate new version**. **Copy to new storyboard** allows reordering. Applying a board appends editable clips as one undoable project edit. **Replace regenerated scenes** swaps media in existing clips while retaining their timing and edits. Split or missing clips and replacements shorter than the existing trim need a separate edit. Earlier takes remain in the project. Reload if the timeline revision changed in another tab.

Takes are H.264 MP4 at 24 fps with a maximum long edge of 1280 pixels. Source or model output is trimmed to duration or extended using the last frame. The final exporter uses the project settings. Text and effects rendered into a take can be changed by regenerating it. The timeline editor can trim, arrange and layer the resulting clips.

## Model setup

1. Provision an offline ComfyUI server with the required nodes and weights. Export a trusted API-format graph to a directory outside the project library. Set `REELIO_COMFY_DIR` on the Reelio server to that directory. For example, use `coast.json` for a graph named `coast`. Keep operator-owned graphs free of secrets, private paths, external nodes and untrusted code.
2. Set exactly one positive `CLIPTextEncode.inputs.text` to `REELIO_PROMPT`. Provide one [SaveVideo](https://docs.comfy.org/built-in-nodes/SaveVideo) output configured for a single MP4. Maximum result size is 128 MiB. Optionally put `REELIO_SEED` and `REELIO_SECONDS` in numeric inputs that take a seed and seconds. Convert seconds to frame counts inside the graph if needed.
3. For a source, set either `LoadImage.inputs.image` or [LoadVideo](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_video.py) `inputs.file` to `REELIO_SOURCE`. For a shared image add another `LoadImage` with `inputs.image` set to `REELIO_REFERENCE`. Every declared visual slot requires a matching selection. Omit unused slots.
4. In **Models and usage**, add **Local ComfyUI**, select **Generate video**, enter the graph name, loopback port (default 8188) and required CPU, RAM and GPU memory. Save and choose the profile per scene. Reelio validates the graph layout locally. The server must still have working nodes and weights.
5. For an optional compatible server, allow its HTTPS origin with `REELIO_MODEL_API_ORIGINS` and configure encrypted storage using the [gateway guide](model-gateway.md). Choose **ComfyUI HTTPS video API**, configure the graph name and estimated USD per scene, save, then store the bearer key. The service must expose the [ComfyUI server routes](https://docs.comfy.org/development/comfyui-server/comms_routes) at the origin root and accept bearer authentication. This adapter uses [input uploads](https://github.com/Comfy-Org/ComfyUI/blob/master/server.py), prompt submission, history, view and queue deletion. It does not target arbitrary vendor APIs.

No automatic external fallback is used. Review the destination, prompt, graph, visual selection and estimated charge for **each** external attempt. Media requires a separate checkbox. The configured rate is an estimate. The provider controls actual billing. Only selected visual inputs are transmitted, as re-encoded PNGs or trimmed silent MP4s up to 64 MiB each with randomized filenames. The installed graph itself goes to the server. The local editor binds approval to that request, media hashes, settings, run, scene and attempt. A changed request needs fresh approval.

## Integration and verification

The API exposes model choices through `GET /api/generation/models`. Create or list productions at `/api/projects/{project_id}/generation`. A POST accepts a unique request UUID, current timeline revision, continuity and ordered scenes. Supply a previous run ID and zero-based regeneration indices to reuse other scenes. Read status and control jobs through the existing project workflow routes. Review a pending scene at `/generation/{run_id}/{task_id}/quote` under the project and approve through the local editor. Apply the result through `POST /generation/{run_id}/assemble` with the current revision and an optional `replace_run`.

Run these checks from the repository root with the development dependencies, Chrome, FFmpeg and FFprobe installed.

```sh
(cd backend && .venv/bin/python -m pytest -q tests/test_generation.py)
npm run build
backend/.venv/bin/python scripts/verify_generation.py
```

The API tests generate synthetic media, render all ten offline workflows plus a manual take, inspect a keyed frame, check silent input preparation, regenerate one scene, export and decode the combined MP4, verify timing, undo and exercise failure recovery. Consent tests reject unapproved requests before network access. The browser test uses a disposable project. To additionally run actual model inference, set `REELIO_TEST_OFFLINE_GRAPH` to an absolute path to a trusted offline API graph with its dependencies installed on loopback port 8188. The live test skips when that path is absent.
