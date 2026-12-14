# Story context in candidate ranking

Clipping ranks topics and transcript density using words inside the candidate range. If a cue has no word timings, it contributes its text when the entire cue fits. A question-and-answer explanation requires both the prompt and its likely reply. Source activity still contributes when the transcript is absent or sparse.

The [generated question-and-answer clip](demos/fold-question-and-answer.mp4) came from the highest-ranked candidate in a synthetic interview. Its selected source range was 0.400–4.830 s, which kept the answer and left the following lesson outside the range. FFprobe measured 4.417 seconds, 106 frames at 24 fps, 288 × 512, and AAC audio.

```sh
PYTHONPATH="$PWD/backend" uv run --directory backend --locked python ../scripts/render_story_context_example.py /tmp/reelio-story-demo
```
