import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import VisualEditor from "@/VisualEditor"
import type { Project, TimelineState } from "@/lib/projects"

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("applies a project-wide colour preset at the current revision", async () => {
  const resolution = { width: 640, height: 360 }
  const frame_rate = { numerator: 24, denominator: 1 }
  const project: Project = {
    id: "project", name: "Visual", created_at: "", updated_at: "", settings: { resolution, frame_rate },
    assets: [{ id: "asset", filename: "clip.mp4", kind: "video", duration_us: 3_000_000,
      resolution, frame_rate, video_codec: "h264", audio_codec: null, has_audio: false }],
    timeline: { tracks: [{ id: "track", name: "Picture", clips: [{ id: "clip", asset_id: "asset",
      source_start_us: 0, source_end_us: 3_000_000, timeline_start_us: 0 }] }] },
  }
  const state: TimelineState = { timeline: project.timeline, revision: 8, can_undo: true, can_redo: false }
  const fetch = vi.fn(async (path: string) => {
    if (path === "/api/visual/colors") return Response.json([{ id: "cinematic", controls: { contrast: .27 }, effects: [] }])
    if (path === "/api/visual/presets") return Response.json([])
    if (path === "/api/visual/model") return Response.json({ available: false, bytes: 250_177, width: 256, height: 144, inference_threads: 1, max_samples: 480 })
    return Response.json({ ...state, revision: 9 })
  })
  const onEdited = vi.fn()
  vi.stubGlobal("fetch", fetch)
  render(<VisualEditor project={project} state={state} mode="eco" onEdited={onEdited} />)
  await screen.findByRole("option", { name: "Cinematic" })
  fireEvent.click(screen.getByLabelText("Grade entire project"))
  fireEvent.click(screen.getByRole("button", { name: "Apply colour preset" }))
  await waitFor(() => expect(onEdited).toHaveBeenCalledWith({ ...state, revision: 9 }))
  expect(fetch).toHaveBeenLastCalledWith("/api/projects/project/visual/edits", expect.objectContaining({
    body: JSON.stringify({ revision: 8, edit: { operation: "grade", clip_id: null, preset: "cinematic", intensity: .65 } }),
  }))
})
