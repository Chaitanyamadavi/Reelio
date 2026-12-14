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

## Beat-synchronized cuts

For video without source audio, choose a style that separates sampled shots, add background music, and enable **Sync cuts to music**. Reelio trims the tails of eligible shots by up to 400 ms to land their joins on recurring onsets. It keeps each shot’s source start and at least 800 ms per shot. If the music has no usable recurring onsets, the short keeps its previous pacing and reports why. Codex and Claude Code can request the same behavior through the scoped clipping tools using `Produce.beat_sync`.

The [beat-synced recap](demos/recap-montage-beat-sync.mp4) uses the original percussion delayed by 290 ms. Its three timeline joins moved from 3.000, 6.000, and 9.000 s to 2.780, 5.780, and 8.780 s. Local onset detection on the exported AAC found an onset at each join in 20 ms analysis windows. FFprobe measured 283 frames at 24 fps, 288 × 512, and a duration of 11.792 s. The encoded picture follows the output frame clock.

```sh
PYTHONPATH="$PWD/backend" REELIO_NODE="$(command -v node)" uv run --directory backend --locked python ../scripts/render_short_form_examples.py /tmp/reelio-beat-demo --beat-sync
```

## Transcript-guided B-roll

Choose up to eight imported videos or images with descriptive filenames under **Transcript-guided B-roll**. Reelio looks for matching words in the selected source transcript and places up to three inserts in retained speech spans. It keeps the primary picture at the opening and separates inserts by at least one second. Each insert is editable and uses only the linked picture from the selected asset. If the words or timing do not match, the short is built with its original picture and reports why. Scoped MCP clients can send the same asset choices in `Produce.broll_ids`.

The [B-roll example](demos/kinetic-caption-reel-broll.mp4) uses the spoken word “paper” to select an original Paper detail clip. The timeline placed it from 1.574 to 2.905 s. A sampled frame showed the insert and the original caption together. FFprobe measured 262 frames at 24 fps, 288 × 512, and 10.917 s. SHA-256 of the fully decoded audio matched the version without B-roll, including while the insert's source played its own test tone.

```sh
PYTHONPATH="$PWD/backend" REELIO_NODE="$(command -v node)" uv run --directory backend --locked python ../scripts/render_short_form_examples.py /tmp/reelio-broll-demo --broll
```
