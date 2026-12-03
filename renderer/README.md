# Renderer

This workspace contains the built-in React/SVG motion compositions,
frame evaluator, and Remotion Node entry point. The Python backend
supplies a validated manifest and staged images in a private export
directory. The renderer writes transparent frames using local
Chrome or Chromium. FFmpeg composites those frames with video and ASS
captions and produces the final MP4.

Install the npm workspace from the repository root with npm ci. Use
the root npm run demo:motion command to create a synthetic project
and browser-playable MP4. The [architecture guide](../docs/architecture.md#motion-and-picture-transitions)
describes the frame limits, transitions, and licensing requirements.
