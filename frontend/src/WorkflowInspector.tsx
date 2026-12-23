import { useEffect, useRef, useState } from "react"
import { Check, GitBranch, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { loadTimeline, request, type Project } from "@/lib/projects"
import { Models, ModelForm, Consent } from "@/Models"
import { AgentResult, ProductionForm, type Production } from "@/Production"
import { MediaIntelligence, MediaResult, type MediaJob, type MediaData } from "@/MediaIntelligence"
import { roles } from "@/lib/production"
import { seconds } from "@/lib/time"

type Task = {
  id: string
  needs: string[]
  action: { kind: "generate" | "import" | "analyze" | "select" | "edit" | "render" | "export" | "model" | "agent" | "media_index" | "clip_speech"; start_us?: number; end_us?: number; deep?: boolean; role?: keyof typeof roles; inspect?: boolean; asset_id?: string; prompt?: string; capability?: string; treatment?: unknown }
}
type State = {
  status: string; progress: number; attempts: number; message: string; approved: boolean
  artifact?: MediaData & { kind: string; summary?: string; tools?: string[]; profile?: string; latency_ms?: number; output?: unknown; start_us?: number; end_us?: number; revision?: number; asset_id?: string } | null
}
type Run = {
  id: string; status: string; cursor: number
  workflow: { name: string; production?: Production; revision: number; tasks: Task[] }
  tasks: Record<string, State>
}
type Summary = { id: string; name: string; updated_at: number }
type Entry = { cursor: number; time: number; task_id?: string; message: string }

const titles = { generate: "Generate scene", media_index: "Media index", clip_speech: "Clip transcription", agent: "Agent", model: "Model request", import: "Import video", analyze: "Analyze source", select: "Select clip", edit: "Edit timeline", render: "Render preview", export: "Export MP4" }
const describe = (error: unknown) => error instanceof Error ? error.message : "Workflow request failed."
const active = (status: string) => ["running", "pausing", "cancelling"].includes(status)

function RunDetails({ root, project, id, submit, starting }: { submit: (job: MediaJob) => Promise<boolean>; starting: boolean; root: string; project: Project; id: string }) {
  const [run, setRun] = useState<Run>()
  const [log, setLog] = useState<Entry[]>([])
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [attempt, refresh] = useState(0)
  const path = root + "/" + id

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let stream: EventSource | undefined
    let timer: number | undefined
    let reading = false
    let dirty = false

    function schedule(delay: number) {
      if (signal.aborted || timer !== undefined) return
      timer = window.setTimeout(() => { timer = undefined; void read() }, delay)
    }

    async function read() {
      if (reading) { dirty = true; return }
      reading = true
      try {
        const next = await request<Run>(path, { signal })
        if (signal.aborted) return
        setRun(current => current && current.cursor > next.cursor ? current : next)
        if (!stream) {
          const events = await request<Entry[]>(path + "/events?after=" + Math.max(0, next.cursor - 30), { signal })
          if (signal.aborted) return
          setLog(events.slice(-30))
        }
        setError("")
        if (!active(next.status)) {
          stream?.close()
          stream = undefined
          if (!["cancelled", "succeeded"].includes(next.status)) schedule(5000)
          return
        }
        if (typeof EventSource === "undefined") { schedule(1000); return }
        if (stream) return
        stream = new EventSource("/api/projects" + path + "/stream?after=" + next.cursor)
        stream.onmessage = event => {
          const entry = JSON.parse(event.data) as Entry
          setLog(old => entry.cursor <= (old.at(-1)?.cursor ?? 0) ? old : [...old.slice(-29), entry])
          schedule(150)
        }
        const reconnect = (delay: number) => {
          stream?.close()
          stream = undefined
          schedule(delay)
        }
        stream.addEventListener("idle", () => reconnect(100))
        stream.addEventListener("reconnect", () => reconnect(100))
        stream.onerror = () => reconnect(1500)
      } catch (e) {
        if (!signal.aborted) { setError(describe(e)); schedule(3000) }
      } finally {
        reading = false
        if (dirty) { dirty = false; schedule(150) }
      }
    }
    void read()
    return () => { controller.abort(); stream?.close(); window.clearTimeout(timer) }
  }, [path, attempt])

  async function send(suffix: string, body?: object) {
    setBusy(true)
    setError("")
    try {
      setRun(await request<Run>(path + suffix, { method: "POST", ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) }))
    } catch (e) { setError(describe(e)) }
    finally { setBusy(false); refresh(n => n + 1) }
  }

  const tasks = run?.workflow.tasks ?? []
  const done = tasks.filter(task => run?.tasks[task.id].status === "succeeded").length
  const progress = tasks.reduce((sum, task) => sum + (run?.tasks[task.id].progress ?? 0), 0)
  return <>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="flex flex-wrap items-center gap-2">
      {run && <strong className="mr-auto" aria-live="polite">{done} of {tasks.length} complete · {run.status === "approval" ? "Approval needed" : run.status}</strong>}
      {run && ["running", "approval"].includes(run.status) && <Button size="sm" variant="outline" disabled={busy} onClick={() => send("/control/pause")}>Pause</Button>}
      {run && ["interrupted", "failed", "paused"].includes(run.status) && <Button size="sm" disabled={busy} onClick={() => send("/control/resume")}>Resume</Button>}
      {run && !["succeeded", "cancelled", "cancelling"].includes(run.status) && <Button size="sm" variant="ghost" disabled={busy} onClick={() => send("/control/cancel")}>Cancel workflow</Button>}
      <Button size="sm" variant="ghost" disabled={busy} onClick={() => { setError(""); refresh(n => n + 1) }}>Refresh</Button>
    </div>
    {run && <>
      <progress aria-label="Workflow progress" className="w-full accent-primary" max={tasks.length * 100} value={progress} />
      <p>Starting revision {run.workflow.revision} · {run.id.slice(0, 8)}</p>
      {run.workflow.production && <div className="rounded-xl bg-muted p-3">
        <strong>AI Director · {run.workflow.production.autonomy}</strong>
        <p className="break-words">{run.workflow.production.instruction}</p>
      </div>}
      <ol className="grid gap-2">
        {tasks.map(({ id, action, needs }) => {
          const state = run.tasks[id]
          const title = action.inspect ? "Preview inspection" : action.role ? roles[action.role] : titles[action.kind]
          const data = state.artifact
          const url = "/api/projects" + path + "/tasks/" + id + "/video"
          return <li key={id} className="grid gap-2 rounded-xl border bg-card p-3">
            <div className="flex flex-wrap items-center gap-2">
              {state.status === "succeeded" && <Check size={16} className="text-emerald-700" />}
              <strong>{title}</strong>
              <span className="ml-auto text-primary">{state.status} · {state.progress}%</span>
            </div>
            <small className="break-words text-muted-foreground">{id}{needs.length > 0 && " ← " + needs.join(", ")} · Attempts {state.attempts}{state.approved && " · Approved"}</small>
            {state.message && <p className={state.status === "failed" ? "text-destructive" : ""}>{state.message}</p>}
            {(data?.kind === "media_index" || data?.kind === "clip_speech") && <MediaResult data={data} project={project} busy={starting} submit={submit} />}
            {data?.kind === "agent" && <AgentResult data={data} assets={project.assets} />}
            {data?.asset_id && <span>{project.assets.find(a => a.id === data.asset_id)?.filename ?? data.asset_id}</span>}
            {data?.start_us != null && data.end_us != null && <span>Source range {seconds(data.start_us)}–{seconds(data.end_us)} s</span>}
            {data?.revision != null && <span>Revision {data.revision}</span>}
            {data?.kind === "render" && <video controls preload="metadata" className="w-full max-h-64 rounded-lg bg-black" src={url} aria-label="Workflow preview" />}
            {data?.kind === "export" && <a className="font-semibold text-primary underline" href={url} download="reelio-export.mp4">Download MP4</a>}
            {action.kind === "model" && <>
              <strong>{action.capability}</strong>
              {action.prompt && <p className="whitespace-pre-wrap break-words">{action.prompt}</p>}
              {action.asset_id && <span>{project.assets.find(a => a.id === action.asset_id)?.filename ?? action.asset_id}</span>}
              {state.status === "approval" && <Consent key={attempt} path={path + "/tasks/" + id} disabled={busy || !["running", "approval"].includes(run.status)} approve={body => send("/tasks/" + id + "/approve", body)} />}
              {data?.kind === "model" && <>
                <p>{data.profile} · {data.latency_ms} ms</p>
                {data.output && typeof data.output === "object" && "mime" in data.output ?
                  <a className="text-primary underline" href={"/api/projects" + path + "/tasks/" + id + "/generated"} download>Download generated media</a> :
                  <pre className="max-h-52 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(data.output, null, 2)}</pre>}
              </>}
            </>}
            {action.kind === "generate" && <a className="underline" target="_blank" rel="noopener" href={"#generate/"+project.id+"/"+run.id}>Review in generation studio</a>}
            {state.status === "approval" && action.kind !== "model" && action.kind !== "generate" && <>
              {action.kind === "media_index" && action.deep && <p>Compute visual embeddings locally with the configured CLIP model.</p>}
              {action.kind === "clip_speech" && <p>Transcribe {seconds(action.start_us!)}–{seconds(action.end_us!)} seconds locally with Whisper.</p>}
              {action.kind === "edit" && <p>Apply the selected cuts and any listed operations as one undoable timeline edit.</p>}
              <details><summary className="cursor-pointer">Review task settings</summary><pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(action, null, 2)}</pre></details>
              <Button size="sm" disabled={busy || !["running", "approval"].includes(run.status)} onClick={() => send("/tasks/" + id + "/approve")}>Approve {title.toLowerCase()}</Button>
            </>}
          </li>
        })}
      </ol>
      <details><summary className="cursor-pointer font-semibold">Recent execution log</summary>
        <ol className="grid gap-1 py-2">{log.map(e => <li key={e.cursor}>{new Date(e.time * 1000).toLocaleTimeString()} · {e.task_id ?? "Workflow"} · {e.message}</li>)}</ol>
      </details>
    </>}
  </>
}

export default function WorkflowInspector({ project }: { project: Project }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const formPanel = useRef<HTMLDetailsElement>(null)
  const [open, setOpen] = useState(false)
  const [configVersion, reload] = useState(0)
  const [offset, setOffset] = useState(0)
  const [runs, setRuns] = useState<Summary[]>([])
  const [selected, select] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const root = "/" + project.id + "/workflows"
  const videos = project.assets.filter(asset => asset.kind === "video" && asset.duration_us)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    void request<Summary[]>(offset ? root + "?offset=" + offset : root, { signal: controller.signal }).then(list => {
      if (controller.signal.aborted) return
      setRuns(list)
      select(current => list.some(item => item.id === current) ? current : list[0]?.id || "")
    }).catch(e => { if (!controller.signal.aborted) setError(describe(e)) })
    return () => controller.abort()
  }, [open, root, offset])

  async function start(form: FormData | Production | MediaJob) {
    setError("")
    setBusy(true)
    try {
      const { revision } = await loadTimeline(project.id, AbortSignal.timeout(10000))
      const route = "action" in form ? root + "/media" : "instruction" in form ? root + "/production" : root
      const body = "action" in form ? { request_id: crypto.randomUUID(), revision, ...form } : "instruction" in form ? { request_id: crypto.randomUUID(), revision, production: form } : form.has("capability") ? {
        request_id: crypto.randomUUID(), name: "Model · " + form.get("capability"), revision,
        tasks: [{ id: "inference", action: { kind: "model", ...Object.fromEntries(form) } }],
      } : {
        request_id: crypto.randomUUID(), name: "Clip to MP4", revision,
        tasks: [
          { id: "source", action: { kind: "import", asset_id: form.get("asset") } },
          { id: "analysis", needs: ["source"], action: { kind: "analyze" } },
          { id: "clip", needs: ["analysis"], action: { kind: "select", duration_us: Math.round(Number(form.get("duration")) * 1e6) } },
          { id: "cut", needs: ["clip"], action: { kind: "edit" } },
          { id: "preview", needs: ["cut"], action: { kind: "render" } },
          { id: "final", needs: ["preview"], action: { kind: "export" } },
        ],
      }
      const run = await request<Run & { updated_at: number }>(route, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      if (formPanel.current) formPanel.current.open = false
      setOffset(0)
      setRuns(old => [{ id: run.id, name: run.workflow.name, updated_at: run.updated_at }, ...old])
      select(run.id)
      return true
    } catch (e) { setError(describe(e)); return false }
    finally { setBusy(false) }
  }

  return <>
    <Button size="sm" variant="outline" onClick={() => { dialog.current?.showModal(); setOpen(true); setError("") }}><GitBranch size={15} />Workflows</Button>
    <dialog ref={dialog} onClose={() => setOpen(false)} aria-label="Production workflows" className="m-auto max-h-[90dvh] w-[min(38rem,94vw)] overflow-y-auto rounded-2xl bg-background p-5 text-sm text-foreground shadow-xl backdrop:bg-slate-950/40">
      {open && <div className="grid gap-4">
        <div className="flex items-center justify-between"><h2 className="text-lg font-bold">Production workflows</h2>
          <Button size="icon-sm" variant="ghost" aria-label="Close workflows" onClick={() => dialog.current?.close()}><X size={16} /></Button>
        </div>
        {error && <p role="alert" className="text-destructive">{error}</p>}
        {videos.length > 0 && <MediaIntelligence project={project} videos={videos} submit={start} busy={busy} />}
        <Models onSave={() => reload(v => v + 1)} />
        {videos.length > 0 && <ProductionForm videos={videos} version={configVersion} busy={busy} submit={start} />}
        <ModelForm project={project} submit={form => void start(form)} busy={busy} />
        {videos.length ? <details ref={formPanel} className="rounded-xl border bg-card p-3">
          <summary className="cursor-pointer font-semibold">New clip workflow</summary>
          <p className="my-3">Select a clip from a project video, append it to the timeline, preview and export. You approve the edit and final export separately.</p>
          <form className="grid gap-3" onSubmit={e => { e.preventDefault(); void start(new FormData(e.currentTarget)) }}>
            <label className="grid gap-1">Source video<select className="rounded-md border p-2" name="asset">{videos.map(a => <option key={a.id} value={a.id}>{a.filename}</option>)}</select></label>
            <label className="grid gap-1">Maximum clip length (seconds)<input className="rounded-md border p-2" name="duration" type="number" min=".1" max="7200" step=".1" defaultValue="10" required /></label>
            <Button disabled={busy}>Start workflow</Button>
          </form>
        </details> : <p>Import a video into this project to start a clip workflow.</p>}
        {runs.length > 0 && <label className="grid gap-1">Recent workflows<select className="rounded-md border bg-card p-2" value={selected} onChange={e => select(e.target.value)}>
          {runs.map(item => <option key={item.id} value={item.id}>{item.name} · {new Date(item.updated_at * 1000).toLocaleString()} · {item.id.slice(0, 8)}</option>)}
        </select></label>}
        {(offset > 0 || runs.length >= 50) && <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={!offset} onClick={() => setOffset(offset - 50)}>Newer workflows</Button>
          <Button size="sm" variant="outline" disabled={runs.length < 50} onClick={() => setOffset(offset + 50)}>Older workflows</Button>
        </div>}
        {selected && <RunDetails submit={start} starting={busy} root={root} project={project} id={selected} key={selected + configVersion} />}
      </div>}
    </dialog>
  </>
}
