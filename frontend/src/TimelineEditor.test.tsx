import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import TimelineEditor from "@/TimelineEditor"
import type { Clip, Project, TimelineState } from "@/lib/projects"

const project: Project = {
  id: "cut-project",
  name: "Cut project",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  settings: { resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 } },
  assets: [{
    id: "video", filename: "intro.mp4", kind: "video", duration_us: 1_250_000,
    resolution: { width: 1920, height: 1080 }, frame_rate: { numerator: 30, denominator: 1 },
    video_codec: "h264", audio_codec: "aac", has_audio: true,
  }],
  timeline: { tracks: [] },
}

const clip: Clip = {
  id: "first", asset_id: "video", source_start_us: 0, source_end_us: 1_250_000, timeline_start_us: 0,
}

function state(revision: number, clips: Clip[], canUndo: boolean, canRedo = false): TimelineState {
  return {
    revision, can_undo: canUndo, can_redo: canRedo,
    timeline: { tracks: clips.length ? [{ id: "track", name: "Primary", clips }] : [] },
  }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("adds and selects a clip, sends exact trim times, and undoes and redoes", async () => {
  const trimmed = { ...clip, source_start_us: 100_001, source_end_us: 800_000 }
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json(state(0, [], false)))
    .mockResolvedValueOnce(Response.json(state(1, [clip], true)))
    .mockResolvedValueOnce(Response.json(state(2, [trimmed], true)))
    .mockResolvedValueOnce(Response.json(state(3, [clip], true, true)))
    .mockResolvedValueOnce(Response.json(state(4, [trimmed], true)))
  vi.stubGlobal("fetch", fetch)
  render(<TimelineEditor project={project} />)

  const media = await screen.findByLabelText("Media to add")
  fireEvent.change(media, { target: { value: "video" } })
  fireEvent.click(screen.getByRole("button", { name: "Add to timeline" }))
  const block = await screen.findByRole("button", { name: /intro\.mp4 at 0 seconds/ })
  fireEvent.click(block)
  const sourceStart = screen.getByLabelText("Source start (s)")
  fireEvent.change(sourceStart, { target: { value: "0.100001" } })
  fireEvent.change(screen.getByLabelText("Source end (s)"), { target: { value: "0.8" } })
  fireEvent.click(screen.getByRole("button", { name: "Trim" }))

  await waitFor(() => expect(fetch).toHaveBeenNthCalledWith(
    3, "/api/projects/cut-project/timeline/edits",
    expect.objectContaining({ body: JSON.stringify({
      revision: 1,
      edit: { operation: "trim", clip_id: "first", source_start_us: 100001, source_end_us: 800000 },
    }) }),
  ))
  await waitFor(() => expect((screen.getByRole("button", { name: "Undo" }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole("button", { name: "Undo" }))
  await waitFor(() => expect((screen.getByRole("button", { name: "Redo" }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole("button", { name: "Redo" }))
  await waitFor(() => expect(fetch).toHaveBeenNthCalledWith(
    5, "/api/projects/cut-project/timeline/redo", expect.objectContaining({ body: '{"revision":3}' }),
  ))
})

it("shows export status and loads playback after the background job succeeds", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json(state(1, [clip], true)))
    .mockResolvedValueOnce(Response.json({ id: "export-job", revision: 1, status: "queued", error: null }, { status: 202 }))
    .mockResolvedValueOnce(Response.json({ id: "export-job", revision: 1, status: "succeeded", error: null }))
  vi.stubGlobal("fetch", fetch)
  render(<TimelineEditor project={project} />)

  await screen.findByRole("button", { name: /intro\.mp4 at 0 seconds/ })
  fireEvent.click(screen.getByRole("button", { name: "Export" }))
  fireEvent.click(screen.getByRole("button", { name: "Export MP4" }))
  await screen.findByText("Export queued…")
  const video = await screen.findByLabelText("Exported video")
  expect(video.getAttribute("src")).toBe("/api/projects/cut-project/exports/export-job/video")
})

it("lets the user retry after the backend loses an active export job", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json(state(1, [clip], true)))
    .mockResolvedValueOnce(Response.json({ id: "export-job", revision: 1, status: "running", error: null }))
    .mockResolvedValueOnce(Response.json({ detail: "Export not found." }, { status: 404 }))
  vi.stubGlobal("fetch", fetch)
  render(<TimelineEditor project={project} />)

  await screen.findByRole("button", { name: /intro\.mp4 at 0 seconds/ })
  fireEvent.click(screen.getByRole("button", { name: "Export" }))
  fireEvent.click(screen.getByRole("button", { name: "Export MP4" }))
  expect((await screen.findByRole("alert")).textContent).toBe("This export job is no longer available.")
  expect((screen.getByRole("button", { name: "Export MP4" }) as HTMLButtonElement).disabled).toBe(false)
})

it("shows a timeline revision applied by another client on the next refresh", async () => {
  vi.useFakeTimers()
  try {
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json(state(0, [], false)))
      .mockResolvedValueOnce(Response.json(state(1, [clip], true)))
    vi.stubGlobal("fetch", fetch)
    render(<TimelineEditor project={project} />)

    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(screen.getByText("Add media or create a scene")).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(screen.getByRole("button", { name: /intro\.mp4 at 0 seconds/ })).toBeTruthy()
    expect((screen.getByRole("button", { name: "Undo" }) as HTMLButtonElement).disabled).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})

it("creates a canvas scene and enables export without source footage", async () => {
  const empty = state(0, [], false)
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url === "/api/scenes") return Response.json({ templates: ["hero-introduction"], skills: [] })
    if (url.endsWith("/scenes/edits")) {
      const { revision, edit } = JSON.parse(String(options?.body))
      expect(revision).toBe(0)
      expect(edit.operation).toBe("create")
      expect(edit.scene.start_us).toBe(0)
      Object.assign(empty, { revision: 1, can_undo: true, timeline: {
        tracks: [], scenes: [{ ...edit.scene, layers: [], duration_us: 3_000_000, content_offset_us: 0,
          content_duration_us: null, background: { transparent: false, colour: null, gradient_to: null, angle: 135 } }],
      } })
      return Response.json({ revision: 1, scene_ids: [edit.scene.id], can_undo: true })
    }
    return Response.json(empty)
  })
  vi.stubGlobal("fetch", fetch)
  render(<TimelineEditor project={{ ...project, assets: [] }} />)
  fireEvent.click(await screen.findByRole("button", { name: "Add media or create a scene" }))
  fireEvent.click(await screen.findByRole("button", { name: "Add empty scene" }))
  const sceneStrip = await screen.findByRole("button", { name: /^Scene 1$/ })
  expect(sceneStrip).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: /^Export$/ }))
  expect((screen.getByRole("button", { name: "Export MP4" }) as HTMLButtonElement).disabled).toBe(false)
})
