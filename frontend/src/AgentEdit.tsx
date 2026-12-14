import { useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowRight, Check, FileVideo, Sparkles } from "lucide-react"
import { Button } from "@/components/ui/button"
import { directorRequest, type Render, type Status } from "@/lib/director"
import { createProject, importAsset, type Project } from "@/lib/projects"
import { uploadLongRecording } from "@/lib/clipping"
import { seconds } from "@/lib/time"
import { recipes, type Style } from "@/lib/skills"

type Provider = "codex" | "claude"
type Connections = Record<Provider, "missing" | "sign-in" | "ready">
type EditReview = {
  plan_id: string; aspect: string; title: string | null; captions: boolean
  cuts: { asset_id: string; source_start_us: number; source_end_us: number }[]
}
type Job = {
  id: string; session: string; status: "working" | "ready" | "cancelled" | "failed"
  stage: string; style: Style; summary: string; warning: string; review?: EditReview | null
}
const providerNames = { codex: "Codex", claude: "Claude Code" }
const sessionKey = (project: string) => `reelio.director.${project}`
const field = "brief-field"
const errorText = (error: unknown) => error instanceof Error ? error.message : "Reelio could not complete the request."

function readPreference(key: string) {
  try { return localStorage.getItem(key) } catch { return null }
}
function remember(key: string, value: string) {
  try { localStorage.setItem(key, value) } catch { /* The editor still works without browser storage. */ }
}
function savedProvider(): Provider {
  return readPreference("reelio.provider") === "claude" ? "claude" : "codex"
}

function AgentPicker({ provider, select, disabled, report }: {
  provider: Provider; select: (next: Provider) => void; disabled: boolean; report: (ready: boolean) => void
}) {
  const [connections, setConnections] = useState<Connections>()
  const [checking, setChecking] = useState(true)
  const [error, setError] = useState("")
  async function check() {
    setChecking(true)
    setError("")
    setConnections(undefined)
    try { setConnections(await directorRequest<Connections>("/editor/agents")) }
    catch (error) { setError(errorText(error)) }
    finally { setChecking(false) }
  }
  useEffect(() => {
    let active = true
    void directorRequest<Connections>("/editor/agents").then(value => { if (active) setConnections(value) })
      .catch(error => { if (active) setError(errorText(error)) })
      .finally(() => { if (active) setChecking(false) })
    return () => { active = false }
  }, [])
  const connection = connections?.[provider]
  useEffect(() => report(connection === "ready"), [connection, report])
  function choose(next: Provider) {
    remember("reelio.provider", next)
    select(next)
  }
  return <div className="agent-picker">
    <label>Editing agent<select className={field} value={provider} disabled={disabled} onChange={event => choose(event.target.value as Provider)}>
      <option value="codex">Codex</option><option value="claude">Claude Code</option>
    </select></label>
    <div className="agent-connection">
      {connection === "ready" ? <span className="connected"><Check size={14} /> Signed in</span> :
        <span>{checking || !connections && !error ? "Checking your agents…" : connection === "missing" ? "Agent not installed" : "Sign in to connect"}</span>}
      {!checking && connection !== "ready" && <Button variant="outline" size="sm" type="button" disabled={disabled || checking} onClick={() => void check()}>Check again</Button>}
    </div>
    {connections && connection !== "ready" && <p>Install and sign in to {providerNames[provider]}, then return here.
      {" "}<a href={provider === "codex" ? "https://developers.openai.com/codex/cli" : "https://code.claude.com/docs/en/quickstart"} target="_blank" rel="noreferrer">Setup guide</a></p>}
    {error && <p role="alert">{error}</p>}
  </div>
}

function Authorization({ provider, checked, change, disabled }: {
  provider: Provider; checked: boolean; change: (next: boolean) => void; disabled: boolean
}) {
  return <label className="project-authorization"><input type="checkbox" checked={checked} disabled={disabled}
    onChange={event => change(event.target.checked)} />
    <span>Allow {providerNames[provider]} to use this project’s instructions, agent cut timings and measured editing traits. Video and audio stay on this device.</span>
  </label>
}

function submitEdit(project: string, provider: Provider, style: Style, instruction: string, sources?: string[], references?: string[], session?: string) {
  return directorRequest<Job>(`/projects/${project}/automation`, "POST", {
    provider, style, instruction, sources, references, session, authorized: true,
  })
}

export function NewEdit({ style, open, close }: { style: Style; open: (project: string) => void; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [instruction, setInstruction] = useState("")
  const [provider, setProvider] = useState(savedProvider)
  const [ready, setReady] = useState(false)
  const [allowed, setAllowed] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [reference, setReference] = useState<File>()
  const [progress, setProgress] = useState("")
  const [error, setError] = useState("")
  const [stagedProjectId, setStagedProjectId] = useState<string>()
  const staged = useRef<{ project: Project; ids: Map<File, string> }>(null)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => {
    dialog.current?.showModal()
    return () => controller.current?.abort()
  }, [])
  function choose(next: Provider) { setProvider(next); setAllowed(false) }

  async function begin(event: FormEvent) {
    event.preventDefault()
    if (controller.current || !ready || !allowed || !files.length || files.length > 12 || (!instruction.trim() && style === "custom")) return
    const pending = new AbortController()
    controller.current = pending
    setError("")
    try {
      setProgress("Preparing your project…")
      const name = files[0].name.replace(/\.[^.]+$/, "").trim().slice(0, 100) || "New edit"
      const current = staged.current ?? { project: await createProject(name), ids: new Map<File, string>() }
      staged.current = current
      setStagedProjectId(current.project.id)
      const add = async (file: File) => {
        if (pending.signal.aborted) throw new DOMException("Import cancelled", "AbortError")
        const existing = current.ids.get(file)
        if (existing) return existing
        setProgress(`Importing ${file.name}…`)
        const asset = file.size >= 64 * 1024 * 1024
          ? await uploadLongRecording(current.project.id, file, pending.signal, false,
            fraction => setProgress(`Importing ${file.name} · ${Math.round(fraction * 100)}%`))
          : await importAsset(current.project.id, file, pending.signal)
        current.ids.set(file, asset.id)
        return asset.id
      }
      const sources = []
      for (const file of files) sources.push(await add(file))
      const references = reference ? [await add(reference)] : []
      if (pending.signal.aborted) throw new DOMException("Import cancelled", "AbortError")
      setProgress("Starting your edit…")
      const job = await submitEdit(current.project.id, provider, style, instruction, sources, references)
      remember(sessionKey(current.project.id), job.session)
      open(current.project.id)
    } catch (error) {
      if (!pending.signal.aborted) setError(errorText(error))
      else setError("Import paused. Start again to resume your project.")
    } finally { controller.current = null; setProgress("") }
  }

  const title = recipes.find(recipe => recipe.id === style)?.title
  return <dialog ref={dialog} className="edit-dialog" onCancel={event => { event.preventDefault(); if (!progress) close() }}>
    <form onSubmit={event => void begin(event)}>
      <header><div><p className="product-label">New edit</p><h2>{style === "custom" ? "What are we making?" : title}</h2></div>
        <Button type="button" variant="outline" size="sm" disabled={!!progress} onClick={close}>Close</Button></header>
      <label>Describe your edit <textarea className={field} rows={3} maxLength={1400} value={instruction}
        disabled={!!progress} placeholder="Make a punchy opener, keep the strongest moment, and finish on the product."
        required={style === "custom"} onChange={event => setInstruction(event.target.value)} /></label>
      <label className="upload-choice"><FileVideo size={18} /> Source footage
        <input type="file" accept="video/*,.mkv,.m4v" multiple required disabled={!!progress}
          onChange={event => setFiles(Array.from(event.target.files ?? []))} /></label>
      {files.length > 12 && <p role="alert">Choose up to 12 source videos per edit.</p>}
      <label className="upload-choice">Reference video <span>Optional</span>
        <input type="file" accept="video/*,.mkv,.m4v" disabled={!!progress}
          onChange={event => setReference(event.target.files?.[0])} /></label>
      <AgentPicker provider={provider} select={choose} disabled={!!progress} report={setReady} />
      <Authorization provider={provider} checked={allowed} change={setAllowed} disabled={!!progress} />
      {progress && <p role="status">{progress}</p>}
      {error && <p role="alert" className="brief-error">{error}</p>}
      <div className="brief-actions">
        <Button type="submit" disabled={!!progress || !ready || !allowed || !files.length || files.length > 12 || (!instruction.trim() && style === "custom")}>Start editing <ArrowRight size={15} /></Button>
        {progress && progress !== "Starting your edit…" && <Button type="button" variant="outline" onClick={() => controller.current?.abort()}>Pause import</Button>}
        {error && stagedProjectId && <Button type="button" variant="ghost" onClick={() => open(stagedProjectId)}>Open project</Button>}
      </div>
    </form>
  </dialog>
}

function ProposedEdit({ review, project }: { review: EditReview; project: Project }) {
  const duration = review.cuts.reduce((sum, cut) => sum + cut.source_end_us - cut.source_start_us, 0)
  return <section className="cut-review" aria-label="Proposed edit">
    <p>{review.aspect} · {review.captions ? "Generate captions" : "No new captions"}</p>
    {review.title && <p>Opening title “{review.title}”</p>}
    {review.cuts.length ? <details>
      <summary>{review.cuts.length} {review.cuts.length === 1 ? "shot" : "shots"} · {seconds(duration)} s of footage</summary>
      <ol aria-label="Source ranges in playback order">
        {review.cuts.map((cut, index) => <li key={index}>
          <bdi>{project.assets.find(asset => asset.id === cut.asset_id)?.filename ?? "Source video"}</bdi>
          <span>{seconds(cut.source_start_us)}–{seconds(cut.source_end_us)} s</span>
        </li>)}
      </ol>
    </details> : <p>Keep existing cuts</p>}
  </section>
}

function renderUrl(root: string, render: Render) {
  return `/api${root}/renders/${render.id}/content`
}

export default function AgentEdit({ project, revision, onEdited, onPreview }: {
  project: Project; revision?: number; onEdited: () => void; onPreview: (url: string, revision: number) => void
}) {
  const [provider, setProvider] = useState(savedProvider)
  const [connected, setConnected] = useState(false)
  const [allowed, setAllowed] = useState(false)
  const [preferredStyle, setStyle] = useState<Style>()
  const [instruction, setInstruction] = useState("")
  const [job, setJob] = useState<Job | null>(null)
  const [session, setSession] = useState(() => readPreference(sessionKey(project.id)))
  const [status, setStatus] = useState<Status>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const root = `/projects/${project.id}/director/sessions/${session}`
  const style = preferredStyle ?? job?.style ?? "custom"

  useEffect(() => {
    let alive = true
    let timer: number
    async function refresh() {
      let delay = 5000
      try {
        if (document.hidden) return
        const next = await directorRequest<Job | null>(`/projects/${project.id}/automation`)
        if (!alive) return
        if (next?.status === "working") delay = 1200
        setJob(next)
        if (next) { setSession(next.session); remember(sessionKey(project.id), next.session) }
      } catch { /* Keep the current edit visible across temporary connection issues. */ }
      finally { if (alive) timer = window.setTimeout(() => void refresh(), delay) }
    }
    void refresh()
    return () => { alive = false; window.clearTimeout(timer) }
  }, [project.id, job?.id])

  useEffect(() => {
    if (!session) return
    let alive = true
    let timer: number
    async function refresh() {
      let delay = 4000
      try {
        if (document.hidden) return
        const next = await directorRequest<Status>(`${root}/status`)
        if (next.status === "running" || next.status === "queued") delay = 950
        if (alive) setStatus(next)
      } catch { /* A legacy or removed session can be replaced with a new edit. */ }
      finally { if (alive) timer = window.setTimeout(() => void refresh(), delay) }
    }
    void refresh()
    return () => { alive = false; window.clearTimeout(timer) }
  }, [root, session, job?.status, status?.status])

  const currentPlan = status?.session_id === session && (!job?.review || job.review.plan_id === status?.plan_id)
  const finalized = status?.session_id === session && status.status === "finalized"
  const waiting = currentPlan && status?.status === "approval" ? status.receipts.find(item => item.status !== "succeeded") : undefined
  const isExport = !!waiting && status?.receipts.at(-1)?.stage_id === waiting.stage_id
  // A cancelled refinement leaves the previously reviewed preview available.
  const pending = job?.status === "ready" || (isExport && job?.status !== "working") ? waiting : undefined
  const renders = status?.session_id === session ? status.renders : []
  const preview = renders.findLast(render => render.preview && render.status === "succeeded")
  const final = renders.findLast(render => !render.preview && render.status === "succeeded")
  // Show the last completed preview during a refinement, including if the new run fails.
  const previewUrl = preview ? renderUrl(root, preview) : ""
  const announced = useRef("")
  useEffect(() => {
    if (preview && previewUrl && previewUrl !== announced.current) {
      announced.current = previewUrl
      onPreview(previewUrl, preview.revision)
      onEdited()
    }
  }, [preview, previewUrl, onEdited, onPreview])
  const stalePreview = isExport && preview && revision !== undefined && revision > preview.revision
  const hasVideo = project.assets.some(asset => asset.kind === "video" && asset.duration_us)
  const working = job?.status === "working" || status?.status === "running" || status?.status === "queued"

  async function run(operation: () => Promise<void>) {
    if (busy) return
    setBusy(true); setError("")
    try { await operation() }
    catch (error) { setError(errorText(error)) }
    finally { setBusy(false) }
  }

  function send(event: FormEvent) {
    event.preventDefault()
    if (!allowed || !connected || !hasVideo || working || !(style !== "custom" || instruction.trim())) return
    void run(async () => {
      const next = await submitEdit(project.id, provider, style, instruction, undefined, undefined, session ?? undefined)
      remember(sessionKey(project.id), next.session)
      setSession(next.session); setJob(next); setInstruction("")
    })
  }

  function approve() {
    if (!pending || stalePreview || !status?.plan_id) return
    void run(async () => {
      if (!pending.approved) {
        const path = `${root}/stages/${pending.stage_id}`
        const grant = await directorRequest<{ token: string }>(`${path}/grant`, "POST", undefined, true)
        await directorRequest(`${path}/approve`, "POST", grant)
      }
      setStatus(await directorRequest<Status>(`${root}/resume`, "POST", { plan_id: status.plan_id }))
      onEdited()
    })
  }

  return <section className="agent-edit" aria-labelledby="agent-edit-heading">
    <div className="director-heading"><span aria-hidden="true"><Sparkles size={17} /></span><h2 id="agent-edit-heading">AI Director</h2></div>
    {job?.status === "working" && <p role="status">{job.stage}…</p>}
    {(status?.status === "running" || status?.status === "queued") && job?.status !== "working" && <p role="status">Preparing your video…</p>}
    {job?.status === "failed" && <p role="alert" className="brief-error">{job.stage}</p>}
    {job?.status === "cancelled" && <p role="status">Edit cancelled.</p>}
    {currentPlan && job?.summary && job.status === "ready" && <p className="direction-summary">{job.summary}</p>}
    {currentPlan && job?.warning && <p role="status">{job.warning}</p>}
    {status?.status === "failed" && <p role="alert" className="brief-error">{status.detail || "The video could not be prepared."} Try again or request a revised edit.</p>}
    {pending && stalePreview && <p role="status">The timeline changed after this preview. Use Export for your current timeline or request a new edit.</p>}
    {pending && !stalePreview && <div className="review-step">
      <strong>{isExport ? "Preview ready" : "Your edit is ready to apply"}</strong>
      {!isExport && job?.review && <ProposedEdit review={job.review} project={project} />}
      <p>{isExport ? "Watch the preview, request a change, or approve the final export." : "Approve the proposed changes to see your preview."}</p>
      <Button type="button" disabled={busy} onClick={approve}>{isExport ? "Approve and export" : "Approve edit"}</Button>
    </div>}
    {final && <a className="download-result" href={renderUrl(root, final)} download="reelio-export.mp4">{revision !== undefined && final.revision < revision ? `Download earlier export (revision ${final.revision})` : "Download finished video"} <ArrowRight size={15} /></a>}
    {(working || pending) && <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void run(async () => {
      if (job?.status === "working") await directorRequest(`/projects/${project.id}/automation/${job.id}/cancel`, "POST")
      else setStatus(await directorRequest<Status>(`${root}/cancel`, "POST"))
    })}>{working ? "Cancel current edit" : "Cancel this version"}</Button>}
    {finalized ? <p role="status">This Director session is finalized. Use manual controls to keep editing, or start a new edit from the homepage.</p> :
    <form className="edit-brief" onSubmit={send}>
      <label>{session ? "Request a change" : "Describe your edit"}
        <textarea className={field} rows={3} maxLength={1400} value={instruction} disabled={working || busy}
          placeholder={session ? "Try a stronger opening or a warmer look." : "Make a crisp product video with a quick opening."}
          onChange={event => setInstruction(event.target.value)} /></label>
      <label>Style<select aria-label="Style" className={field} value={style} disabled={working || busy} onChange={event => setStyle(event.target.value as Style)}>
        {recipes.map(recipe => <option key={recipe.id} value={recipe.id}>{recipe.title}</option>)}
      </select></label>
      <details open={!connected || undefined}><summary>{connected ? "Connected agent" : "Agent setup"}</summary>
        <AgentPicker provider={provider} select={next => { setProvider(next); setAllowed(false) }} disabled={busy || !!working} report={setConnected} />
      </details>
      <Authorization provider={provider} checked={allowed} change={setAllowed} disabled={busy || !!working} />
      {!hasVideo && <p>Import a video with a readable duration to start an AI edit.</p>}
      <Button type="submit" disabled={busy || !!working || !connected || !allowed || !hasVideo || !instruction.trim() && style === "custom"}>
        {session ? "Send refinement" : "Start editing"} <ArrowRight size={15} />
      </Button>
    </form>}
    {error && <p role="alert" className="brief-error">{error}</p>}
  </section>
}
