import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import GenerateShorts from "@/GenerateShorts"
import { uploadLongRecording } from "@/lib/clipping"

vi.mock("@/lib/clipping", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/clipping")>(),
  uploadLongRecording: vi.fn(async () => ({ id: "asset", filename: "local.mp4", kind: "video" })),
}))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

const file = new File(["video"], "local.mp4", { type: "video/mp4" })
const analysis = { id: "job", status: "succeeded", candidate_revision: 0 }
const items = [1, 2].map(id => ({
  id: String(id), explanations: ["Measured motion"], excerpt: "",
  start_us: id * 60_000_000, end_us: id * 60_000_000 + 10_000_000,
}))

it("accepts one drop, ranks before production, and waits for each playable preview", async () => {
  const routes: string[] = []
  const queued: unknown[] = []
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    routes.push(url)
    if (url === "/api/projects") return Response.json({ id: "source" })
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/job/highlights")) {
      expect(JSON.parse(String(options.body)).mode).toBe("auto")
      return Response.json({ revision: 1, items })
    }
    if (url.endsWith("/job/shorts")) {
      expect(JSON.parse(String(options.body))).toMatchObject({
        candidate_ids: ["1", "2"], revision: 1, style: { cut: "off" }, output: { width: 720 },
      })
      return Response.json({ items: items.map(({id}) => ({
        candidate_id: id, short: { project_id: "draft" + id, revision: 1 },
      })) })
    }
    if (url.endsWith("/draft1/preview")) return Response.json({ id: "first", status: "running" })
    if (url.endsWith("/exports/first")) return Response.json({ id: "first", status: "succeeded" })
    if (url.endsWith("/draft2/preview")) return Response.json({ id: "second", status: "succeeded" })
    if (url.endsWith("/batches")) {
      queued.push(JSON.parse(String(options.body)))
      return Response.json({ id: "batch" + queued.length, items: [{ status: "succeeded" }] })
    }
    throw new Error(url)
  }))
  render(<GenerateShorts />)
  const button = screen.getByRole("button", {name:"Generate Shorts"})
  fireEvent.drop(button, { dataTransfer: { files: [file, file] } })
  expect(screen.getByRole("alert").textContent).toContain("one")
  expect(routes).toEqual([])
  fireEvent.drop(button, { dataTransfer: { files: [file] } })
  const second = await screen.findByLabelText("Short 2 preview", {}, {timeout:3000})
  expect(second.getAttribute("src")).toBe("/api/projects/draft2/exports/second/video")
  expect(screen.getAllByText(/Captions unavailable/)).toHaveLength(2)
  expect(screen.getAllByRole("link", { name:"Open timeline" })[0].getAttribute("href")).toBe("#editor/draft1/manual")
  expect(screen.getByText("Source 00:01:00 – 00:01:10")).toBeTruthy()
  expect(routes.slice(-3)).toEqual([
    "/api/projects/source/clipping/shorts/draft1/preview",
    "/api/projects/draft1/exports/first",
    "/api/projects/source/clipping/shorts/draft2/preview",
  ])
  expect(routes.some(url => /agents|automation|download/.test(url))).toBe(false)
  expect(queued).toEqual([])
  const originals = screen.getAllByRole("button", { name: "Original quality" })
  const verticals = screen.getAllByRole("button", { name: "Vertical Short" })
  expect(originals).toHaveLength(2)
  expect(verticals).toHaveLength(2)
  fireEvent.click(originals[0])
  const original = await screen.findByRole("link", { name: "Download Original quality" })
  expect(queued).toEqual([{mode:"eco", items:[{project_id:"draft1", revision:1, format:"original", name:"Reelio-1-original"}]}])
  fireEvent.click(verticals[0])
  const vertical = await screen.findByRole("link", { name: "Download Vertical Short" })
  expect(queued[1]).toEqual({mode:"eco", items:[{project_id:"draft1", revision:1, format:"vertical", name:"Reelio-1-vertical"}]})
  expect(original.getAttribute("href")).toContain("/batches/batch1/draft1/video")
  expect(vertical.getAttribute("href")).toContain("/batches/batch2/draft1/video")
  expect(original.getAttribute("download")).not.toBe(vertical.getAttribute("download"))
  expect(screen.getByRole("link", {name:"Download Original quality"})).toBe(original)
})

it("offers Auto on the same recording when Voice reactions has no evidence", async () => {
  const modes: string[] = []
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (url === "/api/projects") return Response.json({ id: "source" })
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/job/highlights")) {
      modes.push(JSON.parse(String(options.body)).mode)
      return Response.json({ revision: 1, items: [] })
    }
    throw new Error(url)
  }))
  render(<GenerateShorts />)
  fireEvent.click(screen.getByRole("radio", { name: "Voice reactions" }))
  fireEvent.change(screen.getByLabelText("Local video"), { target: {files:[file]} })
  await screen.findByText(/No clear changes in vocal delivery/)
  expect(screen.queryByRole("article")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Run Auto" }))
  await screen.findByText(/No sustained activity/)
  expect(modes).toEqual(["voice_reactions", "auto"])
  expect(uploadLongRecording).toHaveBeenCalledTimes(1)
})

it("cancels the analysis and resumes from the same recording without creating filler drafts", async () => {
  let cancelled = false
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/projects") return Response.json({ id: "source" })
    if (url.endsWith("/highlights/analysis")) return Response.json(cancelled ? analysis : {
      ...analysis, stage:"Sampling", status:"running", completed_chunks:0, total_chunks:3,
    })
    if (url.endsWith("/cancel")) cancelled = true
    if (url.endsWith("/highlights")) return Response.json({ items: [] })
    return Response.json({ ...analysis, status:cancelled ? "cancelled" : "running" })
  }))
  render(<GenerateShorts />)
  fireEvent.change(screen.getByLabelText("Local video"), { target: {files:[file]} })
  await screen.findByText(/Sampling/)
  fireEvent.click(screen.getByRole("button", {name:"Cancel"}))
  fireEvent.click(await screen.findByRole("button", {name:"Resume generation"}, {timeout:3000}))
  expect((await screen.findByRole("alert")).textContent).toContain("No sustained activity")
  expect(uploadLongRecording).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole("article")).toBeNull()
})
