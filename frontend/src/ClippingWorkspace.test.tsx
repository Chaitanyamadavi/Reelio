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

it.each([
  {id: "kinetic-caption-reel", name: "Kinetic Caption Reel", cut: "pauses", duration: 25, beat: false},
  {id: "recap-montage", name: "Recap Montage", cut: "shots", duration: 20, beat: true},
])("generates editable shorts with $name", async (style) => {
  let revision = 0
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : null
    if (url.endsWith("/analyses") && body) return Response.json(completed)
    if (url.endsWith("/analyses") || url.endsWith("/batches") || url.includes("/shorts?")) return Response.json({items: [], next_offset: null})
    if (url.endsWith("/styles")) return Response.json([
      {id: style.id, style: {name: style.name, target_duration_us: style.duration * 1_000_000,
        camera_intensity: .28, motion_intensity: .48, caption_y: 72, cut: style.cut, captions: "karaoke", camera: "face"}},
    ])
    if (url.endsWith("/generate")) {
      expect(body.revision).toBe(0)
      expect(body.duration_us).toBe(style.duration * 1_000_000)
      revision = 1
    }
    if (url.endsWith("/select")) {
      expect(body.ids).toEqual(["candidate"])
      revision = 2
    }
    if (url.endsWith("/shorts")) {
      expect(body.revision).toBe(2)
      expect(body.style_id).toBe(style.id)
      expect(body.beat_sync).toBe(style.beat)
      expect(body.music_id).toBe(style.beat ? "music" : undefined)
      expect(body.broll_ids).toEqual(style.beat ? [] : ["paper-detail"])
      expect(body.candidate_ids).toEqual(["candidate"])
      expect(body.output).toMatchObject({width: 1080, fps: 30})
      return Response.json({items: [{short: {project_id: "new-short", candidate_id: "candidate", revision: 1, name: "New short"}, error: null, beat_aligned_cuts: style.beat ? 3 : null, broll_placements: style.beat ? null : 1}]})
    }
    return Response.json({revision, items: revision ? [{...candidate, selected: revision === 2}] : [], next_offset: null})
  })
  vi.stubGlobal("fetch", fetch)
  const open = vi.fn()
  const withMusic = {...project, assets: [...project.assets, {
    id: "music", filename: "Beat.wav", kind: "audio" as const, duration_us: 20_000_000, has_audio: true,
    resolution: null, frame_rate: null, video_codec: null, audio_codec: "pcm_s16le",
  }, {
    id: "paper-detail", filename: "Paper detail.png", kind: "image" as const, duration_us: null, has_audio: false,
    resolution: {width: 360, height: 640}, frame_rate: null, video_codec: null, audio_codec: null,
  }]}
  render(<ClippingWorkspace project={withMusic} library={<span>Media library</span>} openProject={open} />)
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4))
  fireEvent.click(await screen.findByText("Short-form templates"))
  expect(screen.getByLabelText(style.name + " rendered example").getAttribute("src")).toContain(style.id)
  fireEvent.click(screen.getByRole("button", {name: "Use " + style.name}))
  fireEvent.click(screen.getByRole("button", {name: "Start analysis"}))
  fireEvent.click(await screen.findByRole("button", {name: "Rank candidates"}))
  expect(await screen.findByText("Opens with a question.")).toBeTruthy()
  fireEvent.click(screen.getByRole("checkbox", {name: "Include short"}))
  if (style.beat) {
    fireEvent.change(screen.getByRole("combobox", {name: "Music"}), {target: {value: "music"}})
    fireEvent.click(screen.getByRole("checkbox", {name: /Sync cuts to music/}))
  } else {
    fireEvent.click(screen.getByText("Transcript-guided B-roll"))
    fireEvent.click(screen.getByRole("checkbox", {name: "Paper detail.png"}))
  }
  fireEvent.click(screen.getByRole("button", {name: "Generate 1 shorts"}))
  fireEvent.click(await screen.findByRole("button", {name: "Open editor"}))
  expect(open).toHaveBeenCalledWith("new-short")
  expect(screen.getByText(style.beat ? /Aligned 3 cuts to music/ : /Inserted 1 B-roll shots/)).toBeTruthy()
})
