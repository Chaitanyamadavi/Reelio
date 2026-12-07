import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import AudioEditor from "@/AudioEditor"
import type { Project, TimelineState } from "@/lib/projects"

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it("places a built-in effect as one revisioned audio edit", async () => {
  const project: Project = {
    id: "sound-project", name: "Sound project", created_at: "", updated_at: "",
    settings: { resolution: { width: 640, height: 360 }, frame_rate: { numerator: 30, denominator: 1 } },
    assets: [], timeline: { tracks: [] },
  }
  const state: TimelineState = { timeline: project.timeline, revision: 8, can_undo: true, can_redo: false }
  const onEdited = vi.fn()
  const fetch = vi.fn().mockResolvedValueOnce(Response.json([{ id: "click", duration_us: 65_000 }]))
    .mockResolvedValueOnce(Response.json({ ...state, revision: 9 }))
  vi.stubGlobal("fetch", fetch)
  render(<AudioEditor project={project} state={state} time={1250000} mode="eco" onEdited={onEdited} />)
  await screen.findByRole("option", { name: "click" })
  fireEvent.change(screen.getByLabelText("Audio library"), { target: { value: "sound:click" } })
  expect(screen.getByLabelText("Audition selected audio").getAttribute("src")).toBe("/api/audio/sounds/click")
  fireEvent.click(screen.getByRole("button", { name: "Place audio" }))
  await waitFor(() => expect(onEdited).toHaveBeenCalledWith({ ...state, revision: 9 }))
  expect(fetch).toHaveBeenLastCalledWith("/api/projects/sound-project/audio/edits", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ revision: 8, edit: { operation: "add_clip", sound: "click", role: "effects", start_us: 1250000, gain_db: -13 } }),
  }))
})
