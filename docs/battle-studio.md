# Anime & Cinematic Battle Studio

Open **Battle Studio** from Home, **Create Video**, or the project toolbar. The direct route is `/#battle`. New projects run at 24 fps. Use a blank timeline for the first assembly.

## Produce an original duel

1. Choose two original fighters. Edit their descriptions, costumes, silhouettes and accents. Download the generated reference sheets or import costume images into the project library. Select a location, lighting, style and aspect.
2. Enter a premise and choose **Replan story & replace shots**. This replaces the current shot list, including any per-shot overrides. The local planner uses a duel structure with an opening, attack, counter, energy pulse, optional fracture and resolution. Starting with the second fighter's name switches the aggressor. Try “Vey leaps to defend the beacon. A fracture threatens both rivals.”
3. Edit individual shots. Choose a lead, action, duration of 1–8 seconds, camera and effect. The plan holds the two fighters on opposite screen sides. **Save board** stores the plan on the project timeline. Reopen from the project selector. Use the editor timeline history to undo or redo saved revisions.
4. Optionally import authorized music and a contact sound. Choose a registered template color grade. Music loops across the production. Cuts can move up to 180 ms earlier to a detected beat or, for sparse scores, a transient. Without a nearby cue the shot keeps its full duration. The sound and camera impact occur at 55% of shots with an effect. Check this point manually on AI footage.
5. Generate and play the individual takes. Each take identifies its origin and model. Review checks duration, aspect, and six sampled frames for contrast, motion and the expected color on each side. Color matching can miss costume changes and can flag intentional lighting changes. Review character identity, anatomy, narrative and continuity by eye.
6. Select **Retake shot** or change a shot, then **Regenerate selected**. Flagged and missing takes are preselected. Reelio verifies the prior assets and reuses matching shots. Changing shared direction, cast or aspect requires generating all shots again. Changing the mix or template grade needs only reassembly.
7. Choose **Assemble & export**. The editable cut contains project media, camera effects, a grade and any selected audio tracks. A later assembly can replace the unchanged studio cut. Reelio blocks rebuilding over unrelated or manually edited timelines. Use **Open in Editor** for further edits. Download the MP4 directly from the studio.

| Aspect | Output |
| --- | --- |
| Landscape 16:9 | 1280 × 720 |
| Portrait 9:16 | 720 × 1280 |
| Cinema 21:9 | 1680 × 720 |

## How shots are made

**Local procedural animation** uses an articulated two-fighter rig, layered scenery, camera motion and particle effects. The local planner is rule-based. Free-form descriptions and costume images are creative references. The rig responds to structured controls. It does not infer costumes or generate pixels from natural language. Standard backend installs include the existing OpenCV dependency. Run `uv sync --project backend --locked` when updating an older environment.

**AI video** uses the [Generation studio graph setup](generative-video.md). Choose a configured ComfyUI or compatible API graph per shot. The shared direction, identity descriptions, costume text, scene prompt, movement and seed go to that model. For an image input, choose a project image or use the procedural storyboard frame. For a video input, choose library footage. A shared AI reference applies to every AI shot, so use graphs with compatible reference slots. Costume images remain local unless selected as model inputs or shared references. External jobs require editor approval for the destination, prompt, uploads and estimated charge. Model adherence depends on the graph and weights.

## Automation and verification

The MCP tools are `plan_battle`, `save_battle`, `generate_battle`, `review_battle` and `assemble_battle`. Use the current project revision, a fresh request UUID per production, and `get_workflow` for progress. For retakes pass the previous run ID and zero-based `regenerate` indices. Use the existing export flow after approval. The matching HTTP routes live under `/api/projects/{project_id}/battle`. The frames route returns procedural artwork only.

Run the focused checks from the repository root with the backend environment installed. The browser check requires Playwright and Google Chrome. Audio flags are optional. Use media you are authorized to import.

```sh
cd backend
.venv/bin/python -m pytest -q tests/test_battle.py tests/test_generation.py tests/test_mcp.py::test_stdio_discovery_projects_and_input_validation
cd ..
npm run build
backend/.venv/bin/python scripts/verify_battle.py --score /path/to/score.wav --impact /path/to/hit.wav
```

The browser script uses a temporary project, verifies a one-shot retake, and saves the finished MP4 and timeline under `artifacts/battle/`. Live model tests require an installed graph and are opt-in.
