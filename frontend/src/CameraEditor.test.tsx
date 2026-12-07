import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import CameraEditor from "@/CameraEditor"
import type { Project, TimelineState } from "@/lib/projects"

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("uses padded framing when automatic tracking cannot choose a subject", async () => {
  const size = { width: 640, height: 360 }
  const rate = { numerator: 24, denominator: 1 }
  const project: Project = {
    id: "project", name: "Camera", created_at: "", updated_at: "",
    settings: { resolution: size, frame_rate: rate },
    assets: [{ id: "asset", filename: "source.mp4", kind: "video", duration_us: 6_000_000,
      resolution: size, frame_rate: rate, video_codec: "h264", audio_codec: "aac", has_audio: true }],
    timeline: { tracks: [{ id: "track", name: "Picture", clips: [{ id: "clip", asset_id: "asset",
      source_start_us: 1_000_000, source_end_us: 5_000_000, timeline_start_us: 0 }] }] },
  }
  const state: TimelineState = { timeline: project.timeline, revision: 7, can_undo: true, can_redo: false }
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    id: "job", asset_id: "asset", status: "succeeded", method: "face", stage: "Complete", progress: 100,
    start_us: 1_000_000, end_us: 5_000_000, interval_us: 500_000, subjects: [],
  })).mockResolvedValueOnce(Response.json({ ...state, revision: 8 }))
  const onEdited = vi.fn()
  vi.stubGlobal("fetch", fetch)

  render(<CameraEditor project={project} state={state} mode="eco" onEdited={onEdited} />)
  fireEvent.change(screen.getByLabelText("Framing"), { target: { value: "face" } })
  fireEvent.click(screen.getByRole("button", { name: "Auto reframe" }))
  await screen.findByText(/Kept a padded composition/)
  await waitFor(() => expect(onEdited).toHaveBeenCalledWith({ ...state, revision: 8 }))
  expect(fetch).toHaveBeenLastCalledWith("/api/projects/project/camera/edits", expect.objectContaining({
    body: JSON.stringify({ revision: 7, edit: { operation: "reframe", clip_id: "clip", aspect: "9:16", framing: "fit" } }),
  }))
})
