# Short-form templates

Open **Intelligent clipping** and expand **Short-form templates**. Each card plays a local example and selects the editing style and suggested candidate duration. Review candidate ranges before building and exporting the editable shorts. Creator Process, Rapid Product, and Recap Montage use scene-change samples taken once per second. They preserve the source range when there is no usable change. Title cards and animated hooks use the optional motion renderer.

The examples use original four-shot Fold Lamp footage and synthetic sound. The narration examples share a source so differences in caption style and timing are visible. The recap uses the silent footage and original synthesized percussion.

| Example | Duration | Frames | Timeline cuts | Crossfades | Caption cues |
| --- | ---: | ---: | ---: | ---: | ---: |
| Kinetic Caption Reel | 10.917 s | 262 | 0 | 0 | 4 |
| Creator Process Reel | 14.250 s | 342 | 3 | 3 | 4 |
| Rapid Product Reel | 14.250 s | 342 | 3 | 3 | 4 |
| Micro Story Reel | 13.167 s | 316 | 0 | 0 | 4 |
| Recap Montage | 12.000 s | 288 | 3 | 3 | 0 |

FFprobe measured H.264 at 288 × 512 and 24 frames per second with an AAC audio stream in each MP4. The timeline supplied the edit and caption counts. Caption placement was reviewed on sampled frames.

To regenerate the examples, install the workspace dependencies and use FFmpeg with `flite`, `drawtext`, and the runtime's required codecs. Select the supported Node installation for the motion renderer.

```sh
PYTHONPATH="$PWD/backend" REELIO_NODE="$(command -v node)" uv run --directory backend --locked python ../scripts/render_short_form_examples.py ../frontend/src/assets
```

## Story context in candidate ranking

Clipping ranks topics and transcript density using words inside the candidate range. If a cue has no word timings, it contributes its text when the entire cue fits. A question-and-answer explanation requires both the prompt and its likely reply. Source activity still contributes when the transcript is absent or sparse.

The [generated question-and-answer clip](demos/fold-question-and-answer.mp4) came from the highest-ranked candidate in a synthetic interview. Its selected source range was 0.400–4.830 s, which kept the answer and left the following lesson outside the range. FFprobe measured 4.417 seconds, 106 frames at 24 fps, 288 × 512, and AAC audio.

```sh
PYTHONPATH="$PWD/backend" uv run --directory backend --locked python ../scripts/render_story_context_example.py /tmp/reelio-story-demo
```
