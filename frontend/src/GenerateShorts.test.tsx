import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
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
      return Response.json({ revision: 1, items, target: 10, reason: "Repeated moments were skipped." })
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
  const second = await screen.findByLabelText("horizontal preview", {}, {timeout:3000})
  expect(screen.getByText("Found 2 of 10 distinct moments. Repeated moments were skipped.")).toBeTruthy()
  expect(second.getAttribute("src")).toBe("/api/projects/draft1/exports/first/video")
  expect(screen.getAllByText(/Captions unavailable/)).toHaveLength(1)
  expect(screen.getAllByRole("link", { name:"Open timeline" })[0].getAttribute("href")).toBe("#editor/draft1/manual")
  expect(screen.getByText("Source 00:01:00 – 00:01:10")).toBeTruthy()
  expect(routes.slice(-4)).toEqual([
    "/api/projects/source/clipping/shorts/draft1/preview",
    "/api/projects/draft1/exports/first",
    "/api/projects/source/clipping/shorts/draft1/preview",
    "/api/projects/draft1/exports/first",
  ])
  expect(routes.some(url => /agents|automation|download/.test(url))).toBe(false)
  expect(queued).toEqual([])
  const originals = screen.getAllByRole("button", { name: "Original quality" })
  const verticals = screen.getAllByRole("button", { name: "Export Vertical" })
  expect(originals).toHaveLength(1)
  expect(verticals).toHaveLength(1)
  fireEvent.click(originals[0])
  const original = await screen.findByRole("link", { name: "Download Original quality" })
  expect(queued).toEqual([{mode:"eco", items:[{project_id:"draft1", revision:1, format:"original", name:"Reelio-1-original"}]}])
  fireEvent.click(verticals[0])
  const vertical = await screen.findByRole("link", { name: "Download Vertical" })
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

it("renders only the selected pair and prioritizes a new selection over queued work", async () => {
  const ten = Array.from({length:10}, (_, i) => ({...items[0], id: String(i + 1)}))
  const previews: string[] = []
  let finish!: () => void
  const paused = new Promise<void>(resolve => { finish = resolve })
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/highlights")) return Response.json({items:ten, target:10, revision:1})
    if (url.endsWith("/shorts")) {
      const ids = JSON.parse(String(options.body)).candidate_ids
      expect(ids).toEqual(ten.map(item => item.id))
      return Response.json({items:ten.map(({id}) => ({
        candidate_id:id, short:{project_id:"draft" + id, revision:1},
      }))})
    }
    if (url.endsWith("/preview")) {
      expect(JSON.parse(String(options.body)).mode).toBe("eco")
      const id = url.split("/").at(-2)!
      previews.push(id)
      if (id === "draft1") await paused
      return Response.json({id, status:"succeeded"})
    }
    throw new Error(url)
  }))
  render(<GenerateShorts />)
  fireEvent.change(screen.getByLabelText("Local video"), { target: {files:[file]} })
  await screen.findByText("Short 1 of 10")
  await waitFor(() => expect(previews).toEqual(["draft1"]))
  fireEvent.click(screen.getByRole("button",{name:"Short 10"}))
  finish()
  await screen.findByLabelText("horizontal preview")
  expect(previews).toEqual(["draft1", "draft10", "draft10"])
  expect(screen.getByRole("link", {name:"Open timeline"}).getAttribute("href")).toBe("#editor/draft10/manual")
  for (const name of ["Original quality", "Export Vertical", "Export Horizontal"]) {
    expect(screen.getByRole("button", {name})).toBeTruthy()
  }
})

it("cancels a running variant, then retries it without rebuilding the other preview", async () => {
  const formats: string[] = []
  let cancelled = false
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/highlights")) return Response.json({items, target:10, revision:1})
    if (url.endsWith("/shorts")) return Response.json({items:[{
      candidate_id:"1", short:{project_id:"draft", revision:1},
    }]})
    if (url.endsWith("/preview")) {
      const format = JSON.parse(String(options.body)).format
      formats.push(format)
      return Response.json({id:format, status:formats.length === 1 ? "running" : "succeeded", stage:"Encoding"})
    }
    if (url.endsWith("/cancel")) cancelled = true
    return Response.json({status:cancelled ? "cancelled" : "running"})
  }))
  render(<GenerateShorts />)
  fireEvent.change(screen.getByLabelText("Local video"), {target:{files:[file]}})
  await screen.findByText(/Encoding/)
  fireEvent.click(screen.getAllByRole("button",{name:"Cancel preview"})[0])
  await screen.findByLabelText("horizontal preview")
  expect(cancelled).toBe(true)
  fireEvent.click(screen.getByRole("button",{name:"Retry preview"}))
  await screen.findByLabelText("vertical preview")
  expect(formats).toEqual(["vertical","horizontal","vertical"])
})
