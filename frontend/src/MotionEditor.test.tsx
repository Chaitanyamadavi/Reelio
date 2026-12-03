import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import MotionEditor from "@/MotionEditor"
import type { Project } from "@/lib/projects"

const project: Project = {
  id: "project", name: "Motion", created_at: "", updated_at: "", assets: [],
  timeline: { tracks: [] },
  settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("applies a complete motion preset with the revision from the motion view", async () => {
  const fetch = vi.fn((path: string, options: RequestInit) => {
    if (path === "/api/motion/presets") return Promise.resolve(Response.json([
      { name: "cinematic_title", label: "Cinematic title", kind: "title_card" },
    ]))
    if (path.endsWith("/presets") && options.method === "POST") {
      return Promise.resolve(Response.json({ revision: 8, element_id: null, motion_count: 1, transition_count: 0 }, { status: 201 }))
    }
    return Promise.resolve(Response.json({ revision: 7, elements: [], transitions: [], windows: {} }))
  })
  vi.stubGlobal("fetch", fetch)
  const onEdited = vi.fn()
  render(<MotionEditor project={project} revision={7} span={2_000_000} onEdited={onEdited} />)
  await screen.findByRole("option", { name: "Cinematic title" })
  fireEvent.change(screen.getByLabelText("Preset text"), { target: { value: "Launch" } })
  fireEvent.click(screen.getByRole("button", { name: "Apply motion preset" }))
  await waitFor(() => expect(onEdited).toHaveBeenCalled())
  expect(fetch).toHaveBeenCalledWith("/api/projects/project/motion/presets", expect.objectContaining({
    body: JSON.stringify({ revision: 7, preset: "cinematic_title", start_us: 0, end_us: 2_000_000, text: "Launch", properties: null }),
  }))
})
