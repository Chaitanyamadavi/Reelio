import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import Projects from "@/Projects"
import type { MediaAsset, Project } from "@/lib/projects"

vi.mock("@/TimelineEditor", () => ({ default: () => null }))

const project: Project = {
  id: "test-id",
  name: "Launch video",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
  timeline: { tracks: [] },
  assets: [],
}

const video: MediaAsset = {
  id: "media-id",
  filename: "sample & demo.mp4",
  kind: "video",
  duration_us: 1_250_000,
  resolution: { width: 1280, height: 720 },
  frame_rate: { numerator: 30000, denominator: 1001 },
  video_codec: "h264",
  audio_codec: "aac",
  has_audio: true,
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("creates a project and uploads media from a file picker", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json([]))
    .mockResolvedValueOnce(Response.json(project, { status: 201 }))
    .mockResolvedValueOnce(Response.json(video, { status: 201 }))
  vi.stubGlobal("fetch", fetch)

  render(<Projects />)

  await screen.findByRole("option", { name: "Select a project" })
  fireEvent.change(screen.getByLabelText("Project name"), { target: { value: project.name } })
  fireEvent.click(screen.getByRole("button", { name: "Create project" }))
  await screen.findByRole("heading", { name: project.name })
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/projects", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ name: project.name }),
  }))

  const file = new File(["sample"], video.filename, { type: "video/mp4" })
  const input = screen.getByLabelText("Media file")
  fireEvent.change(input, { target: { files: [file] } })
  fireEvent.submit(input.closest("form")!)
  await screen.findByText(video.filename)

  expect(screen.getByText("1.25 s")).toBeTruthy()
  expect(screen.getByText("1280 × 720")).toBeTruthy()
  expect(screen.getByText("30000/1001 fps")).toBeTruthy()
  expect(screen.getByText("aac")).toBeTruthy()
  expect(fetch).toHaveBeenNthCalledWith(3,
    "/api/projects/test-id/assets?filename=sample+%26+demo.mp4",
    expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    }),
  )
})

it("opens an existing project and shows actionable import errors", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json([project]))
    .mockResolvedValueOnce(Response.json(project))
    .mockResolvedValueOnce(Response.json({ detail: "Install FFprobe." }, { status: 503 }))
  vi.stubGlobal("fetch", fetch)

  render(<Projects />)

  await screen.findByRole("option", { name: project.name })
  fireEvent.change(screen.getByLabelText("Open project"), { target: { value: project.id } })
  await screen.findByRole("heading", { name: project.name })
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/projects/test-id", expect.anything())

  const input = screen.getByLabelText("Media file")
  fireEvent.change(input, { target: { files: [new File(["sample"], video.filename)] } })
  fireEvent.submit(input.closest("form")!)
  expect((await screen.findByRole("alert")).textContent).toBe("Install FFprobe.")
  expect(screen.getByText("No media imported yet.")).toBeTruthy()
})
