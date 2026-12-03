import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import TypographyEditor from "@/TypographyEditor"
import type { Project } from "@/lib/projects"

const project: Project = {
  id: "project", name: "Typography", created_at: "", updated_at: "",
  settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
  timeline: { tracks: [] },
  assets: [{ id: "asset", filename: "speech.mp4", kind: "video", duration_us: 2_000_000,
    resolution: null, frame_rate: null, video_codec: null, audio_codec: "aac", has_audio: true }],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("shows the selected model size before allowing a download request", async () => {
  const fetch = vi.fn((path: string, options: RequestInit) => {
    if (path === "/api/typography/models") return Promise.resolve(Response.json({ tiny: 76, base: 146, small: 467 }))
    if (path.includes("/typography?")) return Promise.resolve(Response.json({ revision: 2, elements: [], spans: [], active: [], next_offset: null }))
    if (options.method === "POST") return Promise.resolve(Response.json({ id: "job", status: "queued", transcript_id: null }))
    return Promise.resolve(Response.json({ detail: "No job" }, { status: 404 }))
  })
  vi.stubGlobal("fetch", fetch)
  render(<TypographyEditor project={project} span={2_000_000} revision={2} onEdited={vi.fn()} />)

  const allow = await screen.findByRole("checkbox", { name: /tiny model download.*76 MB/ }) as HTMLInputElement
  expect(allow.checked).toBe(false)
  fireEvent.click(allow)
  fireEvent.change(screen.getByLabelText("Transcription model"), { target: { value: "small" } })
  const small = screen.getByRole("checkbox", { name: /small model download.*467 MB/ }) as HTMLInputElement
  expect(small.checked).toBe(false)
  fireEvent.click(small)
  fireEvent.click(screen.getByRole("button", { name: "Transcribe" }))
  await screen.findByText("Transcription queued…")
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/projects/project/transcriptions", expect.objectContaining({
    method: "POST", body: JSON.stringify({ asset_id: "asset", model: "small", language: null, device: "cpu", allow_download: true }),
  })))
})
