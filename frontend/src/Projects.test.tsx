import type { ReactNode } from "react"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import Projects from "@/Projects"
import WorkflowInspector from "@/WorkflowInspector"
import type { MediaAsset, Project } from "@/lib/projects"

vi.mock("@/TimelineEditor", () => ({ default: ({ library }: { library: ReactNode }) => library }))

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
  expect(screen.getByRole("link", { name: "Battle Studio" }).getAttribute("href")).toBe("#battle/test-id")
  expect(screen.getByRole("link", { name: "Generate video" }).getAttribute("href")).toBe("#generate/test-id")
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/projects", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ name: project.name }),
  }))

  const file = new File(["sample"], video.filename, { type: "video/mp4" })
  const input = screen.getByLabelText("Media file")
  fireEvent.change(input, { target: { files: [file] } })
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
  expect((await screen.findByRole("alert")).textContent).toBe("Install FFprobe.")
  expect(screen.getByText("No media imported yet.")).toBeTruthy()
})

it("submits a revision-bound workflow and approves just the waiting edit", async () => {
  const root = "/api/projects/test-id/workflows"
  let approved = false
  const status = () => Response.json({
    id: "run", updated_at: 1, cursor: 1, status: approved ? "paused" : "approval",
    workflow: { revision: 7, tasks: [{ id: "cut", action: { kind: "edit" }, needs: ["clip"] }] },
    tasks: { cut: { status: approved ? "pending" : "approval", attempts: 0, progress: 0, approved } },
  })
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith("/timeline/state")) return Response.json({ revision: 7 })
    if (path === root && init.method !== "POST") return Response.json([])
    if (path.includes("/events?")) return Response.json([{ cursor: 1, message: "Checkpoint saved", time: 1 }])
    if (path === root + "/run/tasks/cut/approve" && init.method === "POST") approved = true
    return status()
  })
  vi.stubGlobal("fetch", fetch)
  const { container } = render(<WorkflowInspector project={{ ...project, assets: [video] }} />)
  const dialog = container.querySelector("dialog")!
  dialog.showModal = () => { dialog.open = true }
  fireEvent.click(screen.getByRole("button", { name: "Workflows" }))
  fireEvent.click(screen.getByText("New clip workflow"))
  fireEvent.change(screen.getByLabelText(/Maximum clip length/), { target: { value: "1.2" } })
  fireEvent.click(screen.getByRole("button", { name: "Start workflow" }))
  const approve = await screen.findByRole("button", { name: "Approve edit timeline" })
  const submitted = fetch.mock.calls.find(([url, init]) => url === root && init.method === "POST")
  const workflow = JSON.parse(String(submitted?.[1].body))
  expect(workflow.revision).toBe(7)
  expect(workflow.tasks.map((task: { action: { kind: string } }) => task.action.kind)).toEqual([
    "import", "analyze", "select", "edit", "render", "export",
  ])
  expect(workflow.tasks[0].action.asset_id).toBe(video.id)
  expect(workflow.tasks[2].action.duration_us).toBe(1200000)
  expect(screen.getByRole("progressbar").getAttribute("value")).toBe("0")
  expect(await screen.findByText(/Checkpoint saved/)).toBeTruthy()
  expect(approved).toBe(false)
  fireEvent.click(approve)
  await screen.findByRole("button", { name: "Resume" })
  expect(approved).toBe(true)
})

it("shows external fallback and requires a separate transmission grant", async () => {
  const { Consent } = await import("@/Models")
  const approve = vi.fn()
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    digest: "review-id", external: true, disclosure: "Prompt and JPEG",
    routes: [
      { id: "one", provider: "ollama", model: "local" },
      { id: "two", provider: "ollama_api", model: "vision", origin: "https://model.example" },
    ],
  })))
  render(<Consent path="/project/workflows/job/tasks/inference" disabled={false} approve={approve} />)
  const button = await screen.findByRole("button", { name: "Approve model request" })
  expect(screen.getByText(/Fallback.*model.example/)).toBeTruthy()
  fireEvent.click(button)
  expect(approve).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("checkbox", { name: /I authorize/ }))
  fireEvent.click(button)
  expect(approve).toHaveBeenCalledWith({ digest: "review-id", allow_external: true })
})

it("submits a guided Director brief with only the selected agent model", async () => {
  const root = "/api/projects/test-id/workflows"
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith("/timeline/state")) return Response.json({ revision: 3 })
    if (path === "/api/models") return Response.json({ settings: { profiles: [
      { id: "local-summary", capabilities: ["summary"], enabled: true },
    ] } })
    if (path === root || path.includes("/events?")) return Response.json([])
    if (path.endsWith("/production")) expect(init.method).toBe("POST")
    return Response.json({
      id: "run", updated_at: 1, cursor: 1, status: "succeeded",
      workflow: { name: "AI Director", revision: 3, tasks: [{ id: "story", action: { kind: "agent", role: "story" }, needs: [] }] },
      tasks: { story: { status: "succeeded", progress: 100, attempts: 1, artifact: {
        kind: "agent", profile: "local-summary", summary: "Open on sunrise", output: { role: "story" },
      } } },
    })
  })
  vi.stubGlobal("fetch", fetch)
  const { container } = render(<WorkflowInspector project={{ ...project, assets: [video] }} />)
  const dialog = container.querySelector("dialog")!
  dialog.showModal = () => { dialog.open = true }
  fireEvent.click(screen.getByText("Workflows"))
  fireEvent.click(screen.getByText("New AI Director production"))
  fireEvent.change(await screen.findByLabelText("Production brief"), { target: { value: "Make a 1 second cut." } })
  fireEvent.click(screen.getByText("Models by role"))
  await screen.findAllByText("local-summary · summary")
  fireEvent.change(screen.getByLabelText(/Story and screenplay/), { target: { value: "local-summary:summary" } })
  fireEvent.click(screen.getByText("Start production"))
  expect(await screen.findByText("Open on sunrise")).toBeTruthy()
  const submitted = fetch.mock.calls.find(([url]) => url === root + "/production")
  expect(JSON.parse(String(submitted?.[1].body))).toMatchObject({
    revision: 3, production: { instruction: "Make a 1 second cut.", sources: [video.id],
      models: { story: { profile: "local-summary", capability: "summary" } }, autonomy: "guided", refinement_limit: 2 },
  })
})

it("indexes without speech, reranks by profile and requests only a selected audio range", async () => {
  const { MediaIntelligence } = await import("@/MediaIntelligence")
  const submit = vi.fn().mockResolvedValue(true)
  const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(async () => Response.json({
    indexed: [video.id], warnings: [], matches: [{
      asset_id: video.id, start_us: 200000, end_us: 1000000, dialogue: "", score: 0.7,
      evidence: { start_us: 400000, scene: 2, shot: "graphic", text: "FINAL SCORE", motion: 0.4, energy_dbfs: -30, events: ["cut"], concepts: ["text"], subjects: [] },
    }],
  }))
  vi.stubGlobal("fetch", fetch)
  render(<MediaIntelligence videos={[video]} project={{ ...project, assets: [video] }} submit={submit} busy={false} />)
  fireEvent.click(screen.getByText("Media intelligence"))
  fireEvent.change(screen.getByLabelText(/Analysis profile/), { target: { value: "sports" } })
  fireEvent.click(screen.getByText("Index video"))
  expect(submit).toHaveBeenCalledWith({ asset_id: video.id, action: { kind: "media_index", profile: "sports", ocr: true, deep: false } })
  fireEvent.change(screen.getByLabelText("Search indexed media"), { target: { value: "final score" } })
  fireEvent.click(screen.getByText("Search or rank highlights"))
  expect(await screen.findByText(/FINAL SCORE/)).toBeTruthy()
  expect(JSON.parse(String(fetch.mock.calls[0][1].body))).toEqual({ query: "final score", profile: "sports", asset_id: video.id })
  fireEvent.click(screen.getByText("Preview match"))
  fireEvent.click(screen.getAllByText("Transcribe a selected range")[1])
  fireEvent.click(screen.getAllByText("Review clip transcription")[1])
  expect(submit).toHaveBeenLastCalledWith({ asset_id: video.id, action: { kind: "clip_speech", model: "tiny", start_us: 200000, end_us: 1000000 } })
})
