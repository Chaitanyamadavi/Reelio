# Cinematic motion presets

The Motion editor offers **Editorial chapter** for a serif title card with a reveal and **Portrait credit** for an editable lower third with a slide. Both reserve time for a fade-out on the default timing. The **Iris** transition opens around the center of two touching clips. **Silver print** is an adjustable colour preset with lower saturation, cooler colour temperature, and retained shadow detail.

The [original motion demo](demos/cinematic-motion.mp4) combines both title treatments, the iris, and the grade. FFprobe measured 144 frames at 640 × 360 and 24 fps, with six-second AAC audio. The entire video and audio decoded successfully, and sampled frames showed the graphics and the iris on both sides of the cut.

Generate the demo from the Motion and Visual engines with `npm run demo:motion`. The demo uses the installed local motion renderer and writes under `artifacts/motion-demo`.
