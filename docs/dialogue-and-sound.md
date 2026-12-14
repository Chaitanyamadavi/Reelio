# Dialogue and scene sound

In the Audio editor, **Apply dialogue preset** now includes a 90 Hz high-pass and an 8.2 kHz low-pass alongside normalization, compression and noise reduction. The filter is also available per clip under **Filter low rumble and high hiss**. A local FFmpeg test measured attenuation of a 40 Hz test tone while retaining a 1 kHz tone within the set tolerance.

**Sync effects to edits** can add a rise at a later title or animated scene. It uses the existing spacing rules and keeps manually placed effects. Clients using the Audio Engine can request scene cues with `SoundDesign.include_scenes`.

The [original generated mix](demos/dialogue-and-scene-sound.mp4) contains a scene rise at 4.000 s, a transition effect at 5.000 s, and speech processed through the dialogue preset. FFprobe measured 240 frames at 640 × 360 and 24 fps, with ten seconds of AAC. Both streams decoded from start to finish.

```sh
REELIO_NODE="$(command -v node)" uv run --directory backend --locked python -m reelio_render.audio_demo prepare --destination /tmp/reelio-audio-demo
REELIO_NODE="$(command -v node)" uv run --directory backend --locked python -m reelio_render.audio_demo mix --destination /tmp/reelio-audio-demo
```
