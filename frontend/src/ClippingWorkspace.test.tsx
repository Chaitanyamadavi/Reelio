import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import ClippingWorkspace from "@/ClippingWorkspace"
import type { Project } from "@/lib/projects"
import type { Analysis, Candidate } from "@/lib/clipping"

const project: Project = {
  id: "source", name: "Recording", created_at: "2026-01-01", updated_at: "2026-01-01",
  settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
  timeline: { tracks: [] },
  assets: [{
    id: "recording", filename: "Episode.mp4", kind: "video", duration_us: 75_000_000,
    resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 },
    video_codec: "h264", audio_codec: "aac", has_audio: true,
  }],
}
const completed: Analysis = {
  id: "analysis", status: "succeeded", stage: "Ready", progress: 100, total_chunks: 2,
  completed_chunks: 2, candidate_revision: 0, error: null,
}
const candidate: Candidate = {
  id: "candidate", asset_id: "recording", start_us: 2_000_000, end_us: 17_000_000,
  score: .68, components: {hook: .72}, explanations: ["Opens with a question."],
  excerpt: "What makes a useful cut?", selected: false, origin: "heuristic",
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it("takes a source recording through ranking, selection and editable short generation", async () => {
  let revision = 0
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : null
    if (url.endsWith("/analyses") && body) return Response.json(completed)
    if (url.endsWith("/analyses") || url.endsWith("/batches") || url.includes("/shorts?")) return Response.json({items: [], next_offset: null})
    if (url.endsWith("/styles")) return Response.json([
      {id: "kinetic-caption-reel", style: {name: "Kinetic Caption Reel", target_duration_us: 25_000_000, camera_intensity: .28, motion_intensity: .48, caption_y: 72, cut: "pauses", captions: "karaoke", camera: "face"}},
    ])
    if (url.endsWith("/generate")) {
      expect(body.revision).toBe(0)
      expect(body.duration_us).toBe(25_000_000)
      revision = 1
    }
    if (url.endsWith("/select")) {
      expect(body.ids).toEqual(["candidate"])
      revision = 2
    }
    if (url.endsWith("/shorts")) {
      expect(body.revision).toBe(2)
      expect(body.style_id).toBe("kinetic-caption-reel")
      expect(body.candidate_ids).toEqual(["candidate"])
      expect(body.output).toMatchObject({width: 1080, fps: 30})
      return Response.json({items: [{short: {project_id: "new-short", candidate_id: "candidate", revision: 1, name: "New short"}, error: null}]})
    }
    return Response.json({revision, items: revision ? [{...candidate, selected: revision === 2}] : [], next_offset: null})
  })
  vi.stubGlobal("fetch", fetch)
  const open = vi.fn()
  render(<ClippingWorkspace project={project} library={<span>Media library</span>} openProject={open} />)
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4))
  fireEvent.click(await screen.findByText("Short-form templates"))
  expect(screen.getByLabelText("Kinetic Caption Reel rendered example").getAttribute("src")).toContain("kinetic-caption-reel")
  fireEvent.click(screen.getByRole("button", {name: "Use Kinetic Caption Reel"}))
  fireEvent.click(screen.getByRole("button", {name: "Start analysis"}))
  fireEvent.click(await screen.findByRole("button", {name: "Rank candidates"}))
  expect(await screen.findByText("Opens with a question.")).toBeTruthy()
  fireEvent.click(screen.getByRole("checkbox", {name: "Include short"}))
  fireEvent.click(screen.getByRole("button", {name: "Generate 1 shorts"}))
  fireEvent.click(await screen.findByRole("button", {name: "Open editor"}))
  expect(open).toHaveBeenCalledWith("new-short")
})
