# Building a Reelio template from a reference

## Make an edit

1. Select **Build a template** in the top bar, or open `/#template-builder` on your Reelio server. From an active workflow or editor, the builder opens in a new tab. Give the template a name and pick Custom, Anime, Cinematic, Podcast, Gaming or Product. You can also start with the family settings and edit them without a reference.
2. Choose a **Reference video** you have permission to use. Set **Start** and **Sample** to a representative passage, then choose **Analyze reference**. This replaces the draft settings. Save any changes you want to keep first.
3. Review the nine observations, confidence scores and limitations. Adjust the editing recipe. For example, use a 2,000 ms cut interval and beat sync to look for a suitable beat roughly every two seconds. Clear the interval to follow the normal scene and intensity rules.
4. Choose **Save template**. Reelio renders a six-second animated landscape with sample titles and a pulse track using the production and FFmpeg engines. The preview represents the saved version. An effect that depends on speech, action, a detected face or a long interval may only be visible on suitable footage.
5. Choose a different **New source video** and optionally supply its SRT, WebVTT or timed JSON subtitles. Choose **Create video from template**. Compare the source and result, then download the MP4 or open the editable timeline. Captions use the new source's words. A template alone cannot supply dialogue.

The latest version appears under **My templates** in Ready-to-Go and in the **Collection** menu of Generate Shorts. Use **Production templates** to apply it to an existing video timeline in the professional editor. Applying a template there uses the project's revision and undo history. Existing manual splits are preserved. For a new cut sequence, start with the original video in the builder.

## Reuse and portability

Select a library item and **Version** to view an older recipe and its video. **Save new version** appends a version, including when restoring an older one. **Save a copy** starts an independent history. If another client publishes a version while you edit, reopen the library item before retrying. Existing edits keep their settings and the version they came from.

**Export JSON** downloads the saved recipe. **Import JSON** validates the file and opens a draft. Save it to create an independent local template and fresh demo. A minimal example is shown below.

```json
{
  "schema_version": 1,
  "name": "Measured cuts",
  "category": "Podcast",
  "recipe": {
    "schema_version": 1,
    "intensity": "minimal",
    "shot_interval_ms": 3200,
    "tracking": "face",
    "background": "blur",
    "typography": "fade",
    "caption": {"x": 50, "y": 75, "size": 42, "colour": "#FFFFFF"},
    "normalize": true
  }
}
```

The file contains a name, family and [EditRecipe](advanced-automated-editing.md). The validator rejects unsupported versions, unknown fields, invalid ranges, attached music IDs and library links. Source validation checks media type, dimensions and duration. It reports warnings for silent sources with beat sync, short recordings, caption requirements and foregrounds that cover a background.

## What the analysis can tell you

Reference uploads go to a temporary local project that is removed after analysis. The builder samples up to 60 seconds by default, with a configurable 1–120 second window at six frames per second. The analysis reuses the Director's picture and audio pass. It needs no remote service. An existing asset analyzed through MCP stays in its original project.

| Evidence | How Reelio uses it | Limits |
| --- | --- | --- |
| Abrupt changes, dips in brightness, gradual blends | Derive typical shot spacing and suggest cuts, fades or crossfades | Flashes, movement and short transitions can be ambiguous |
| Tracked features and motion changes | Suggest tracking, zoom, shake and speed ramps | Optical flow needs the optional OpenCV extra. Motion alone cannot establish original playback speed |
| Repeated high-contrast text bands | Estimate position, size, weight, white or yellow text and a possible entrance animation | No OCR, font identification or recovery of precise keyframes |
| Color, contrast, margins, seams, dark corners and persistent edges | Suggest a grade, crop, synchronized fill or blur, vignette or letterbox | Lighting can resemble a grade. A flattened image cannot establish exact layers or a LUT. Logos and custom graphics are omitted |
| Audio level, onsets and their proximity to cuts | Suggest normalization and alignment to beats in the new audio | No reference audio, voices or music are transferred |

Scores describe heuristic evidence strength. They are not calibrated probabilities. Review them during analysis. The library saves the editing settings and demo, excluding the evidence report, reference frames, audio, text and source cut list. Recipe timing uses scenes and beats in the new footage. Automatic production adds at most twelve new boundaries per result and preserves source time across those splits.

## Local API and MCP

The API stores immutable version directories under `.editing-templates` in the projects root. Saving publishes the metadata and MP4 together after a successful render. The library uses `/api/clipping/library` and project operations use `/api/projects/{project_id}/clipping/library`.

| MCP tool | HTTP operation | Use |
| --- | --- | --- |
| `learn_edit_template` | Project POST `/analyze` | Supply project and asset IDs, optional category, start and sample length in microseconds. Inspect observations and edit the returned template |
| `save_edit_template` | Library POST | Pass `request.template` to create or import. Include `request.id` and `request.expected_version` to append |
| `list_edit_templates` | Library GET | Get latest entries with their IDs and versions |
| `export_edit_template` | Library GET `/{id}/{version}` | Read one portable template |
| `validate_edit_template` | Project POST `/validate/{asset_id}` | Pass the target asset and portable template. Review errors and warnings |
| `apply_edit_template` | Project PUT | Apply a saved ID and version at the current timeline revision |

For a new editable production, use `automate_video` with the target asset ID, the source revision in `request.plan.revision` and the exported recipe in `request.plan.recipe`. The default base is `clean-captions`. The builder also uses library POST `/analyze` for raw video, POST `/check` for JSON validation, GET `/{id}` for version history and GET `/{id}/{version}/preview` for the video.

## Verification

Run `npm run build` and then `backend/.venv/bin/python scripts/verify_template_library.py` with local Chrome, Playwright, FFmpeg and FFprobe installed. The test uses disposable projects, two different bundled videos, new subtitles and a generated 75-second recording. It checks preview playback, version switching, JSON import, source isolation, editor changes, Ready-to-Go, highlight generation, stream timing and full decoding of the exported MP4. Backend tests in `backend/tests/test_template_library.py` also exercise known beat-aligned cuts, validation, persistence and recovery after a failed preview.
