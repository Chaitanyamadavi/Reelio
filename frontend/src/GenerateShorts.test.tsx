import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import GenerateShorts from "@/GenerateShorts"
import { uploadLongRecording } from "@/lib/clipping"

vi.mock("@/lib/clipping", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/clipping")>(),
  uploadLongRecording: vi.fn(async () => ({ id: "asset", filename: "local.mp4", kind: "video", duration_us: 300_000_000 })),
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

function openUpload(){
  render(<GenerateShorts/>)
  fireEvent.click(screen.getByRole("button",{name:"Movie Shorts"}))
}

async function prepare() {
  openUpload()
  fireEvent.change(screen.getByLabelText("Local video"),{target:{files:[file]}})
  await screen.findByRole("button",{name:"Pick for me"})
}

function generate() {
  fireEvent.click(screen.getByRole("button",{name:"Generate Shorts"}))
}

it("accepts one drop, ranks before production, and waits for each playable preview", async () => {
  const routes: string[] = []
  const queued: unknown[] = []
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    routes.push(url)
    if (url === "/api/clipping/library") return Response.json([])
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
  openUpload()
  const button = screen.getByRole("button", {name:"Upload a video"})
  fireEvent.drop(button, { dataTransfer: { files: [file, file] } })
  expect(screen.getByRole("alert").textContent).toContain("one")
  expect(routes).toEqual([])
  fireEvent.drop(button, { dataTransfer: { files: [file] } })
  fireEvent.click(await screen.findByRole("radio",{name:"Auto"}))
  expect(routes).toEqual(["/api/projects","/api/clipping/library"])
  generate()
  const second = await screen.findByLabelText("horizontal preview", {}, {timeout:3000})
  expect(screen.getByText("2 of 10 drafts ready. Found 2 of 10 distinct moments. Repeated moments were skipped.")).toBeTruthy()
  expect(second.getAttribute("src")).toBe("/api/projects/draft1/exports/first/video")
  expect(screen.getAllByText(/Captions unavailable/)).toHaveLength(1)
  expect(screen.getAllByRole("link", { name:"Open in Editor" })[0].getAttribute("href")).toBe("#editor/draft1/manual")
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
  await prepare()
  fireEvent.click(screen.getByRole("radio", { name: "Voice reactions" }))
  generate()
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
  await prepare()
  generate()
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
      expect(ids.length).toBeLessThanOrEqual(3)
      return Response.json({items:ten.filter(c=>ids.includes(c.id)).map(({id}) => ({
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
  await prepare()
  generate()
  await screen.findByText("Short 1 of 10")
  await waitFor(() => expect(previews).toEqual(["draft1"]))
  fireEvent.click(screen.getByRole("button",{name:"Short 10"}))
  finish()
  await screen.findByLabelText("horizontal preview")
  expect(previews).toEqual(["draft1", "draft10", "draft10"])
  expect(screen.getByRole("link", {name:"Open in Editor"}).getAttribute("href")).toBe("#editor/draft10/manual")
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
  await prepare()
  generate()
  await screen.findByText(/Encoding/)
  fireEvent.click(screen.getAllByRole("button",{name:"Cancel preview"})[0])
  await screen.findByLabelText("horizontal preview")
  expect(cancelled).toBe(true)
  fireEvent.click(screen.getByRole("button",{name:"Retry preview"}))
  await screen.findByLabelText("vertical preview")
  expect(formats).toEqual(["vertical","horizontal","vertical"])
})

it("keeps distinct timelines on a draft failure and retries just the failed preview", async () => {
  const built: string[][] = []
  let attempts = 0
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/highlights")) {
      expect(JSON.parse(String(options.body))).toMatchObject({mode:"visual_first",target:2})
      return Response.json({items, target:2, revision:1, alternatives:[
        {...items[0],id:"3", start_us:180_000_000, end_us:196_000_000, lower_confidence:true},
      ]})
    }
    if (url.endsWith("/shorts")) {
      const ids: string[] = JSON.parse(String(options.body)).candidate_ids
      built.push(ids)
      return Response.json({items:ids.map(id => id==="2"
        ? {candidate_id:id,error:"Template failed"}
        : {candidate_id:id,short:{project_id:"draft"+id,revision:1}})})
    }
    if (url.endsWith("/preview")) {
      attempts++
      return Response.json(attempts===1 ? {id:"a",status:"failed",error:"Encoder stopped"} : {id:"b",status:"succeeded"})
    }
    throw new Error(url)
  }))
  await prepare()
  fireEvent.click(screen.getByRole("radio",{name:"Visual-first"}))
  fireEvent.change(screen.getByLabelText("Target Shorts"),{target:{value:"2"}})
  generate()
  await screen.findByText("Short 1 of 2")
  expect(screen.getByRole("alert").textContent).toContain("2 of 2 drafts ready")
  expect(screen.getByText("Lower confidence")).toBeTruthy()
  await screen.findByText(/Preview failed.*Encoder stopped/)
  fireEvent.click(screen.getByRole("button",{name:"Retry preview"}))
  await screen.findByLabelText("vertical preview")
  expect(attempts).toBe(3)
  expect(built).toEqual([["1","2"],["3"]])
})

it("selects only approved drafts and checks the exact trim limit before saving", async () => {
  const cuts = items.map(c => ({...c, end_us:c.start_us + 16_000_000}))
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/highlights")) return Response.json({items:cuts, target:10, revision:1})
    if (url.endsWith("/shorts")) return Response.json({items:cuts.map(c => ({
      candidate_id:c.id, short:{project_id:"draft"+c.id, revision:1, minimum_us:15_000_000,
        review:c.id==="1" ? "approved" : "pending"},
    }))})
    if (url.endsWith("/preview")) return Response.json({id:"preview",status:"succeeded"})
    if (url.endsWith("/timeline/state")) return Response.json({revision:1,timeline:{
      tracks:[{clips:[{source_start_us:60_000_000,source_end_us:76_000_000}]}],
    }})
    throw new Error(url)
  }))
  await prepare()
  generate()
  fireEvent.click(await screen.findByRole("button",{name:"Select approved"}))
  expect((screen.getByLabelText("Select short 1") as HTMLInputElement).checked).toBe(true)
  expect((screen.getByLabelText("Select short 2") as HTMLInputElement).checked).toBe(false)
  fireEvent.click(screen.getByRole("button",{name:"Edit"}))
  const end = await screen.findByLabelText("End (s)")
  const save = screen.getByRole("button",{name:"Save edits"}) as HTMLButtonElement
  fireEvent.change(end,{target:{value:"74.999999"}})
  expect(save.disabled).toBe(true)
  fireEvent.change(end,{target:{value:"75"}})
  expect(save.disabled).toBe(false)
})

it("adds and removes seconds from either edge without changing other drafts", async () => {
  const requests: {edge:string;seconds:number;revision:number}[]=[]
  let start=1_000_000, end=16_000_000
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit)=>{
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) return Response.json(analysis)
    if (url.endsWith("/highlights")) return Response.json({items,target:10,revision:1})
    if (url.endsWith("/shorts")) return Response.json({items:items.map(c=>({
      candidate_id:c.id,short:{project_id:"draft"+c.id,revision:1,minimum_us:15_000_000,
        start_us:c.id==="1"?start:c.start_us,end_us:c.id==="1"?end:c.end_us},
    }))})
    if(url.endsWith("/preview"))return Response.json({id:"preview",status:"succeeded"})
    if(url.endsWith("/draft1/duration")){
      const body=JSON.parse(String(options.body))
      requests.push(body)
      if(body.edge==="start")start-=body.seconds*1e6
      else end+=body.seconds*1e6
      return Response.json({project_id:"draft1",revision:body.revision+1,start_us:start,end_us:end,
        duration_us:end-start,minimum_us:15_000_000,review:"pending"})
    }
    throw new Error(url)
  }))
  await prepare()
  generate()
  await screen.findByRole("button",{name:"Add 1 second to the start"})
  const button=(action:string,edge:string)=>screen.getByRole("button",{name:action==="add"?
    `Add 1 second to the ${edge}`:`Remove 1 second from the ${edge}`}) as HTMLButtonElement
  expect(button("remove","start").disabled).toBe(true)
  expect(button("remove","end").disabled).toBe(true)
  fireEvent.click(button("add","start"))
  await screen.findByText("Source 00:00:00 – 00:00:16")
  expect(button("add","start").disabled).toBe(true)
  fireEvent.click(button("add","end"))
  await screen.findByText("Source 00:00:00 – 00:00:17")
  fireEvent.click(button("remove","start"))
  await screen.findByText("Source 00:00:01 – 00:00:17")
  fireEvent.click(button("remove","end"))
  await screen.findByText("Source 00:00:01 – 00:00:16")
  expect(requests).toEqual([
    {edge:"start",seconds:1,revision:1},{edge:"end",seconds:1,revision:2},
    {edge:"start",seconds:-1,revision:3},{edge:"end",seconds:-1,revision:4},
  ])
  fireEvent.click(screen.getByRole("button",{name:"Short 2"}))
  expect(screen.getByText("Source 00:02:00 – 00:02:10")).toBeTruthy()
})

it("keeps incompatible templates out of random selection until inputs are available",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json({id:"source"})))
  const random=vi.spyOn(Math,"random").mockReturnValue(.5)
  try {
    render(<GenerateShorts/>)
    const button=(name:string)=>screen.getByRole("button",{name})
    expect(screen.getAllByRole("button").map(b=>b.textContent?.trim())).toEqual(["Anime Shorts","Podcast Shorts","Movie Shorts","eSports Shorts"])
    fireEvent.click(button("eSports Shorts"))
    fireEvent.change(screen.getByLabelText("Local video"),{target:{files:[file]}})
    await screen.findByText("5:00")
    const face=button("Gameplay + Facecam") as HTMLButtonElement
    expect(face.disabled).toBe(true)
    fireEvent.click(button("Pick for me"))
    expect(button("Clutch Highlight").getAttribute("aria-pressed")).toBe("true")
    fireEvent.change(screen.getByLabelText(/Facecam ·/),{target:{files:[file]}})
    await waitFor(()=>expect(face.disabled).toBe(false))
    fireEvent.click(button("Pick for me"))
    expect(face.getAttribute("aria-pressed")).toBe("true")
  } finally {random.mockRestore()}
})

it("persists branding and sends one Showcase treatment and the full count",async()=>{
  const bodies:object[]=[]
  vi.stubGlobal("fetch",vi.fn(async(url:string,opts:RequestInit)=>{
    if(url==="/api/projects")return Response.json({id:"source"})
    if(url.endsWith("/analysis"))return Response.json(analysis)
    if(url.endsWith("/highlights")){
      expect(JSON.parse(String(opts.body))).toMatchObject({target:15,mode:"visual_first"})
      return Response.json({items:Array.from({length:15},(_,i)=>({...items[0],id:String(i)})),target:15,revision:1})
    }
    if(url.endsWith("/shorts")){
      const body=JSON.parse(String(opts.body))
      bodies.push(body)
      return Response.json({items:body.candidate_ids.map((id:string)=>({candidate_id:id,short:{revision:1,project_id:id}}))})
    }
    if(url.endsWith("/preview"))return Response.json({id:"preview",status:"succeeded"})
    throw new Error(url)
  }))
  const open=async()=>{
    render(<GenerateShorts/>)
    fireEvent.click(screen.getByRole("button",{name:"Anime Shorts"}))
    fireEvent.change(screen.getByLabelText("Local video"),{target:{files:[file]}})
    return await screen.findByLabelText("Channel name") as HTMLInputElement
  }
  fireEvent.change(await open(),{target:{value:"My Studio"}})
  fireEvent.click(screen.getByText("Save branding preset"))
  cleanup()
  expect((await open()).value).toBe("My Studio")
  fireEvent.change(screen.getByLabelText("Target Shorts"),{target:{value:"15"}})
  generate()
  await screen.findByText("Short 1 of 15")
  expect(bodies).toHaveLength(5)
  for(const body of bodies)expect(body).toMatchObject({showcase:{channel:"My Studio",window:.94,dim:.48},style:{name:"Anime Showcase",camera:"fit"}})
  localStorage.removeItem("reelio:shorts:branding")
})

it("passes the requested duration and pacing, scores the picks and queues one batch per format", async () => {
  const batches: {project_id:string; format:string}[][] = []
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    const body = options.body ? JSON.parse(String(options.body)) : {}
    if (url === "/api/projects") return Response.json({id:"source"})
    if (url.endsWith("/highlights/analysis")) {
      expect(body).toMatchObject({full_transcription:false, faces:true})
      return Response.json(analysis)
    }
    if (url.endsWith("/highlights")) {
      expect(body).toMatchObject({window:{min_seconds:20,max_seconds:25}, skip_rejected:true})
      return Response.json({items:items.map(i=>({...i,score:0.83,components:{hook:0.65}})),revision:1})
    }
    if (url.endsWith("/shorts")) {
      expect(body.style).toMatchObject({cut:"brisk",camera:"auto"})
      expect(body.recipe).toMatchObject({schema_version:1,intensity:"aggressive",stabilize:true})
      return Response.json({items:items.map(i=>({candidate_id:i.id, short:{project_id:"draft"+i.id,revision:1,review:"approved"}}))})
    }
    if (url.endsWith("/preview")) return Response.json({id:"preview",status:"succeeded"})
    if (url.endsWith("/batches")) {
      batches.push(body.items)
      return Response.json({id:"batch"+batches.length,items:body.items.map((i:object)=>({...i,status:"succeeded"}))})
    }
    throw new Error(url)
  }))
  await prepare()
  fireEvent.change(screen.getByLabelText("Minimum (s)"),{target:{value:"20"}})
  fireEvent.change(screen.getByLabelText("Maximum (s)"),{target:{value:"25"}})
  fireEvent.change(screen.getByLabelText("Cut pacing"),{target:{value:"brisk"}})
  fireEvent.change(screen.getByLabelText("Editing intensity"),{target:{value:"aggressive"}})
  fireEvent.click(screen.getByLabelText("Stabilize footage"))
  generate()
  await screen.findByText("Candidate quality 83/100")
  fireEvent.click(screen.getByRole("button",{name:"Select approved"}))
  fireEvent.click(screen.getByRole("button",{name:"Export selected · both"}))
  await screen.findByText("↓ Short 2 · horizontal")
  expect(batches.map(batch=>batch.map(item=>item.project_id+" "+item.format))).toEqual([
    ["draft1 vertical","draft2 vertical"],["draft1 horizontal","draft2 horizontal"],
  ])
})
