import { useEffect, useState, type ReactNode } from "react"
import DraftDirector, { type DraftScope } from "@/DraftDirector"
import { AgentSetup } from "@/Landing"
import { Button } from "@/components/ui/button"
import {
  directorRequest, type Brief, type Comparison, type Profile, type Plan, type Session, type SessionItem, type Skill,
  type Status, type Reference, type Validation, type Render,
} from "@/lib/director"
import { importAsset, type Project, type RenderMode } from "@/lib/projects"

const field = "min-w-0 w-full rounded-md border bg-background px-2 py-1.5 text-sm"
const stack = "grid gap-2 border-t pt-3"
const active = new Set(["queued", "running"])
const aspectSizes: Record<string, [number, number]> = {
  "2:3":[1080,1620], "3:2":[1620,1080], "4:3":[1440,1080], "21:9":[2520,1080],
  "16:9": [1920, 1080], "9:16": [1080, 1920], "1:1": [1080, 1080], "4:5": [1080, 1350],
}
const time = (us: number) => `${(us / 1e6).toFixed(2)} s`
const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error)
const pretty = (value: unknown) => JSON.stringify(value, null, 2)

function Details({ title, children }: { title: string; children: ReactNode }) {
  return <details className={stack}><summary className="cursor-pointer text-sm font-semibold">{title}</summary>{children}</details>
}

function RenderCard({ root, render, canCompare, onError }: {
  root: string; render: Render; canCompare: boolean; onError: (message: string) => void;
}) {
  const [checked, setChecked] = useState<number[]>([])
  const [token, setToken] = useState("")
  const [playing, setPlaying] = useState(false)
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const path = `${root}/renders/${render.id}`
  const report = render.report
  async function approve() {
    setToken("")
    try {
      const indices = [...checked].sort()
      const grant = await directorRequest<{ token: string }>(`${path}/frames/grant`, "POST", { indices }, true)
      setToken(`Render ${render.id}, frames ${indices.join(", ")}, one-time token ${grant.token}`)
    } catch (error) { onError(errorMessage(error)) }
  }

  return <article className="grid gap-2 rounded-md border p-2">
    <p className="text-sm font-medium">{render.preview ? "Preview" : "Final export"} · revision {render.revision} · {render.status}</p>
    {render.status === "succeeded" && <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" variant="outline" onClick={() => setPlaying(!playing)}>{playing ? "Hide playback" : "Play"}</Button>
      <a className="text-sm underline" href={`/api${path}/content`} download={`reelio-${render.id}.mp4`}>Download MP4</a>
    </div>}
    {playing && <video className="w-full rounded-md bg-black" controls preload="metadata" src={`/api${path}/content`} />}
    {report && <>
      <p className="text-xs text-muted-foreground">{report.resolution.width} × {report.resolution.height} · {report.frame_rate} fps · {report.frames ?? "unknown"} frames · {time(report.duration_us)}</p>
      <p className="text-xs text-muted-foreground">{report.audio_duration_us === null ? "No audio duration reported" : `Audio ${time(report.audio_duration_us)}`} · audio start offset {report.audio_offset_us ?? "unknown"} μs · {report.clipped_samples} near-full-scale samples</p>
      <ul className="space-y-1 text-xs">{report.findings.map((item, i) => <li key={i}>{item.level} · {item.message}</li>)}</ul>
      {canCompare && <Button type="button" size="sm" variant="outline" onClick={() => {
        void directorRequest<Comparison>(`${path}/comparison`).then(setComparison).catch((error) => onError(errorMessage(error)))
      }}>Compare with measured reference</Button>}
      {comparison && <div className="grid grid-cols-2 gap-2 text-xs">
        <div><b>Reference sample</b><p>Mean shot {time(comparison.reference_average_shot_us)}</p>
          <p>RMS {comparison.reference_audio_rms_dbfs ?? "unavailable"} dBFS</p>
          <div className="flex gap-1">{comparison.reference_colours.map((colour) => <span key={colour} title={colour} className="size-3 rounded-sm border" style={{ backgroundColor: colour }} />)}</div>
        </div>
        <div><b>Edited render</b><p>{comparison.authored_average_shot_us === null ? "No authored shots" : `Mean authored shot ${time(comparison.authored_average_shot_us)}`}</p>
          <p>RMS {comparison.render_audio_rms_dbfs ?? "unavailable"} dBFS</p>
          <div className="flex gap-1">{comparison.render_colours.map((colour) => <span key={colour} title={colour} className="size-3 rounded-sm border" style={{ backgroundColor: colour }} />)}</div>
        </div>
      </div>}
      <div className="grid grid-cols-2 gap-2">
        {report.frames_available.map(({ index, time_us }) => <label key={index} className="grid gap-1 text-xs">
          <img loading="lazy" className="h-20 w-full rounded bg-black object-contain" alt={`Frame ${index + 1} at ${time(time_us)}`} src={`/api${path}/frames/${index}`} />
          <span><input type="checkbox" checked={checked.includes(index)} onChange={(event) => {
            setToken("")
            setChecked(event.target.checked ? [...checked, index] : checked.filter((item) => item !== index))
          }} /> {time(time_us)}</span>
        </label>)}
      </div>
      <Button type="button" size="sm" variant="outline" disabled={!checked.length} onClick={() => void approve()}>Approve selected images for agent</Button>
      {token && <label className="grid gap-1 text-xs">Give this three-minute grant to your agent
        <textarea className={field} value={token} readOnly rows={3} />
      </label>}
    </>}
  </article>
}

type ProjectScope = {project: Project; mode: RenderMode; onEdited: () => void; children: ReactNode}
export default function DirectorPanel(props: ProjectScope | {scope:DraftScope}) {
  return "scope" in props ? <DraftDirector {...props.scope}/> : <ProjectDirector {...props}/>
}

function ProjectDirector({project,mode,onEdited,children}:ProjectScope) {
  const root = `/projects/${project.id}/director`
  const [sessions, setSessions] = useState<SessionItem[]>([])
  const [session, setSession] = useState<Session | null>(null)
  const [status, setStatus] = useState<Status | null>(null)
  const [brief, setBrief] = useState<Brief>({ objective: "", sources: [], references: [], audience: "", content: "general",
    duration_us: 20_000_000, pace: "balanced", format: { aspect: "16:9", resolution: { width: 1920, height: 1080 } } })
  const [imported, setImported] = useState<Project["assets"]>([])
  const [skills, setSkills] = useState<Skill[]>([])
  const [workflow, setWorkflow] = useState("talking-head")
  const [profileId, setProfileId] = useState("")
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [profileJson, setProfileJson] = useState("")
  const [profileName, setProfileName] = useState("")
  const [reference, setReference] = useState<Reference | null>(null)
  const [referenceId, setReferenceId] = useState("")
  const [planJson, setPlanJson] = useState("")
  const [creativeJson, setCreativeJson] = useState("")
  const [optionsJson, setOptionsJson] = useState("{}")
  const [validation, setValidation] = useState<Validation | null>(null)
  const [feedback, setFeedback] = useState("")
  const [feedbackPreview, setFeedbackPreview] = useState("")
  const [preview, setPreview] = useState(true)
  const [exportVideo, setExportVideo] = useState(false)
  const [approvals, setApprovals] = useState(true)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [agent, setAgent] = useState(false)
  const [stageToken, setStageToken] = useState("")
  const [historyShown, setHistoryShown] = useState(2)
  const activeRoot = session ? `${root}/sessions/${session.id}` : ""
  const sessionId = session?.id
  const plan = session?.versions.at(-1)?.plan
  const pending = status?.status === "approval" ? status.receipts.find((item) => item.status !== "succeeded") : undefined
  const running = status ? active.has(status.status) : false
  const renderItems = status?.renders ?? session?.renders ?? []
  const assets = [...project.assets, ...imported.filter((item) => !project.assets.some((asset) => asset.id === item.id))]
  const referenceProgress = reference && active.has(reference.status) ? reference.id : null

  useEffect(() => {
    let live = true
    void Promise.allSettled([
      directorRequest<SessionItem[]>(`${root}/sessions`),
      directorRequest<Skill[]>("/director/skills"),
      directorRequest<Profile[]>("/director/profiles"),
      directorRequest<{ recent_activity: boolean }>("/agent"),
    ]).then(([saved, catalog, library, connection]) => {
      if (!live) return
      if (saved.status === "fulfilled" && Array.isArray(saved.value)) setSessions(saved.value)
      if (catalog.status === "fulfilled" && Array.isArray(catalog.value)) setSkills(catalog.value)
      if (library.status === "fulfilled" && Array.isArray(library.value)) setProfiles(library.value)
      if (connection.status === "fulfilled") setAgent(connection.value.recent_activity)
    })
    const timer = window.setInterval(() => {
      void directorRequest<{ recent_activity: boolean }>("/agent").then((value) => {
        if (live) setAgent(value.recent_activity)
      }).catch(() => { if (live) setAgent(false) })
    }, 10_000)
    return () => { live = false; window.clearInterval(timer) }
  }, [root])

  useEffect(() => {
    if (!sessionId) return
    let live = true
    let prior: string | null | undefined
    async function refresh() {
      try {
        const next = await directorRequest<Status>(`${activeRoot}/status`)
        if (!live) return
        setStatus(next)
        if (next.plan_id !== prior) {
          const priorPlan = prior
          prior = next.plan_id
          const saved = await directorRequest<Session>(activeRoot)
          if (live) {
            setSession(saved)
            const latest = saved.versions.at(-1)?.plan
            if (latest && priorPlan !== undefined) setPlanJson(pretty(latest))
          }
        }
      } catch (problem) { if (live) setError(errorMessage(problem)) }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 1600)
    return () => { live = false; window.clearInterval(timer) }
  }, [activeRoot, sessionId])

  useEffect(() => {
    if (!referenceProgress) return
    let live = true
    const timer = window.setInterval(() => {
      void directorRequest<Reference>(`${root}/references/${referenceProgress}`).then((value) => {
        if (live) setReference(value)
      }).catch((problem) => { if (live) setError(errorMessage(problem)) })
    }, 800)
    return () => { live = false; window.clearInterval(timer) }
  }, [referenceProgress, root])

  async function run(action: () => Promise<void>) {
    setError("")
    setBusy(true)
    try { await action() } catch (problem) { setError(errorMessage(problem)) } finally { setBusy(false) }
  }
  function selectAsset(id: string, role: "sources" | "references", enabled: boolean) {
    const other = role === "sources" ? "references" : "sources"
    setBrief((prior) => ({ ...prior,
      [role]: enabled ? [...prior[role], id] : prior[role].filter((item) => item !== id),
      [other]: enabled ? prior[other].filter((item) => item !== id) : prior[other],
    }))
  }
  function chooseAspect(aspect: string) {
    const [width, height] = aspectSizes[aspect]
    setBrief((prior) => ({ ...prior, format: { ...prior.format, aspect, resolution: { width, height } } }))
  }
  function load(saved: Session) {
    setSession(saved)
    setBrief(saved.brief)
    setStatus(null)
    setPlanJson(saved.versions.length ? pretty(saved.versions.at(-1)?.plan) : "")
    setCreativeJson("")
    setStageToken("")
    setValidation(null)
  }
  async function saveBrief() {
    const body = creativeJson.trim() ? JSON.parse(creativeJson) as Brief : brief
    const saved = session
      ? await directorRequest<Session>(`${activeRoot}/brief`, "PUT", { revision: status?.revision ?? session.revision, brief: body })
      : await directorRequest<Session>(`${root}/sessions`, "POST", body)
    const existing = sessions.filter((item) => item.id !== saved.id)
    setSessions([{ id: saved.id, objective: saved.brief.objective, status: "draft" }, ...existing])
    load(saved)
  }
  async function draft() {
    const recipe = { ...JSON.parse(optionsJson), workflow, mode, preview, export: exportVideo, approvals, profile_id: profileId || null }
    const result = await directorRequest<Plan>(`${activeRoot}/draft`, "POST", { recipe, brief: creativeJson.trim() ? JSON.parse(creativeJson) : brief })
    setPlanJson(pretty(result))
    setValidation(await directorRequest<Validation>(`${activeRoot}/dry-run`, "POST", { plan: result }))
  }
  async function install() {
    if (!session) return
    const result = await directorRequest<Session>(`${activeRoot}/plan`, "PUT", {
      revision: status?.revision ?? session.revision, plan: JSON.parse(planJson),
      feedback: feedback.trim() ? { text: feedback, preview_id: feedbackPreview || null } : null,
    })
    const next = await directorRequest<Status>(`${activeRoot}/status`)
    setSession(result)
    setStatus(next)
    setFeedback("")
  }
  async function command(action: string) {
    const selected = status?.plan_id ?? plan?.id
    const result = await directorRequest<Status>(`${activeRoot}/${action}`, "POST", action === "cancel" ? undefined
      : action === "finalize" ? { revision: status?.revision ?? session?.revision } : { plan_id: selected })
    setStatus(result)
    onEdited()
  }
  async function approveStage(share: boolean) {
    if (!pending) return
    const path = `${activeRoot}/stages/${pending.stage_id}`
    const grant = await directorRequest<{ token: string }>(`${path}/grant`, "POST", undefined, true)
    if (share) setStageToken(`Stage ${pending.stage_id} · ${grant.token}`)
    else {
      await directorRequest<Status>(`${path}/approve`, "POST", grant)
      await command("resume")
    }
  }
  async function saveProfile(kind: "manual" | "reference" | "import" | "edit" | "copy") {
    if (kind === "reference" && reference?.status !== "succeeded") return
    const selected = profiles.find((item) => item.id === profileId)
    const value = kind === "reference" ? { project_id: project.id, reference_id: reference?.id, name: profileName || "Reference style" }
      : kind === "manual" ? { profile: { name: profileName || "Editing style" } }
        : kind === "edit" ? { revision: selected?.revision, profile: JSON.parse(profileJson) }
          : { profile: JSON.parse(profileJson || "{}"), imported: true }
    const path = kind === "edit" ? `/director/profiles/${profileId}` : kind === "copy" ? `/director/profiles/${profileId}/duplicate` : "/director/profiles"
    const saved = await directorRequest<Profile>(path, kind === "edit" ? "PUT" : "POST", kind === "copy" ? undefined : value)
    setProfiles([saved, ...profiles.filter((item) => item.id !== saved.id)])
    setProfileId(saved.id)
    setProfileJson(pretty(saved))
  }
  function profileDownload() {
    const url = URL.createObjectURL(new Blob([profileJson], { type: "application/json" }))
    const link = document.createElement("a")
    link.href = url
    link.download = "reelio-style.json"
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <section data-production className="grid gap-4 p-3" aria-label="Director production">
    <header className="flex flex-wrap items-center justify-between gap-1">
      <h2 className="text-sm font-semibold">Production sessions</h2>
      <span className="text-xs text-muted-foreground">{agent ? "MCP activity in the past minute" : "No recent MCP activity"}</span>
    </header>
    <label className="grid gap-1 text-xs">Session
      <select className={field} value={sessionId ?? ""} disabled={busy} onChange={(event) => {
        const id = event.target.value
        if (!id) { setSession(null); setStatus(null); setPlanJson(""); return }
        void run(async () => load(await directorRequest<Session>(`${root}/sessions/${id}`)))
      }}>
        <option value="">New session</option>
        {sessions.map((item) => <option key={item.id} value={item.id}>{item.objective}</option>)}
      </select>
    </label>
    <Details title="Creative brief and media">
      <label className="grid gap-1 text-xs">Objective
        <textarea className={field} value={brief.objective} rows={2} onChange={(event) => setBrief({ ...brief, objective: event.target.value })} />
      </label>
      <label className="grid gap-1 text-xs">Audience
        <input className={field} value={brief.audience} onChange={(event) => setBrief({ ...brief, audience: event.target.value })} />
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="grid gap-1 text-xs">Content type
          <select className={field} value={brief.content} onChange={(event) => setBrief({ ...brief, content: event.target.value })}>
            {["general", "podcast", "interview", "product", "education", "talking-head", "gaming"].map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs">Aspect
          <select className={field} value={brief.format.aspect} onChange={(event) => chooseAspect(event.target.value)}>
            {Object.keys(aspectSizes).map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs">Target seconds
          <input className={field} type="number" min={0.5} max={900} step={0.5} value={brief.duration_us / 1e6}
            onChange={(event) => setBrief({ ...brief, duration_us: Math.round(Number(event.target.value) * 1e6) })} />
        </label>
        <label className="grid gap-1 text-xs">Pacing
          <select className={field} value={brief.pace} onChange={(event) => setBrief({ ...brief, pace: event.target.value })}>
            {["measured", "balanced", "quick"].map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>
      </div>
      <div className="max-h-40 overflow-auto">
        {assets.map((asset) => <div key={asset.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b py-1 text-xs">
          <span className="min-w-0 flex-1 truncate" title={asset.filename}>{asset.filename}</span>
          <label><input type="checkbox" checked={brief.sources.includes(asset.id)} onChange={(event) => selectAsset(asset.id, "sources", event.target.checked)} /> Source</label>
          {asset.kind === "video" && <label><input type="checkbox" checked={brief.references.includes(asset.id)} onChange={(event) => selectAsset(asset.id, "references", event.target.checked)} /> Reference</label>}
        </div>)}
      </div>
      <label className="grid gap-1 text-xs">Import authorized reference video
        <input className={field} type="file" accept="video/*" disabled={busy} onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (!file) return
          void run(async () => {
            const asset = await importAsset(project.id, file)
            setImported((prior) => [...prior, asset])
            if (asset.kind !== "video") throw new Error("Choose a video to analyze as a reference.")
            selectAsset(asset.id, "references", true)
            setReferenceId(asset.id)
          })
        }} />
      </label>
      <details className="text-xs"><summary className="cursor-pointer">Advanced brief JSON</summary>
        <textarea aria-label="Advanced brief JSON" className={field} rows={6} value={creativeJson} placeholder={pretty(brief)}
          onChange={(event) => setCreativeJson(event.target.value)} />
      </details>
      <Button type="button" size="sm" disabled={busy || running || (!brief.objective.trim() && !creativeJson.trim()) || session?.finalized}
        onClick={() => void run(saveBrief)}>{session ? "Save brief" : "Create session"}</Button>
    </Details>
    <Details title="Reference analysis and style library">
      <label className="grid gap-1 text-xs">Reference sample
        <select className={field} value={referenceId} onChange={(event) => { setReferenceId(event.target.value); setReference(null) }}>
          <option value="">Choose authorized reference</option>
          {assets.filter((item) => brief.references.includes(item.id)).map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}
        </select>
      </label>
      <Button type="button" size="sm" variant="outline" disabled={busy || !!referenceProgress || !referenceId} onClick={() => void run(async () => {
        setReference(await directorRequest<Reference>(`${root}/references`, "POST", { asset_id: referenceId, mode }))
      })}>Analyze locally</Button>
      {reference && <p role="status" className="text-xs">{reference.stage}{reference.error && ` · ${reference.error}`}{reference.cached && " · cached"}{reference.metrics && ` · average shot ${time(reference.metrics.average_shot_us)} · ${reference.metrics.cuts_per_minute} cuts/min`}</p>}
      {reference?.metrics && <ul className="grid gap-1 text-xs text-muted-foreground">{reference.notes.map((note) => <li key={note}>{note}</li>)}</ul>}
      <label className="grid gap-1 text-xs">Saved style
        <select className={field} value={profileId} onChange={(event) => {
          setProfileId(event.target.value)
          const selected = profiles.find((item) => item.id === event.target.value)
          setProfileJson(selected ? pretty(selected) : "")
        }}>
          <option value="">No style profile</option>
          {profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <input className={field} aria-label="New profile name" placeholder="New profile name" value={profileName} onChange={(event) => setProfileName(event.target.value)} />
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void run(() => saveProfile("manual"))}>New manual style</Button>
        <Button type="button" size="sm" variant="outline" disabled={busy || reference?.status !== "succeeded"} onClick={() => void run(() => saveProfile("reference"))}>Save reference style</Button>
      </div>
      <details className="text-xs"><summary className="cursor-pointer">Profile parameters and JSON exchange</summary>
        <textarea aria-label="Style profile JSON" className={field} rows={6} value={profileJson} onChange={(event) => setProfileJson(event.target.value)} />
        <div className="flex flex-wrap gap-2">
          {(["edit", "copy", "import"] as const).map((kind) => <Button key={kind} type="button" size="sm" variant="outline"
            disabled={busy || (kind === "import" ? !profileJson : !profileId)} onClick={() => void run(() => saveProfile(kind))}>
            {{ edit: "Save edits", copy: "Duplicate", import: "Import JSON" }[kind]}
          </Button>)}
          <Button type="button" size="sm" variant="outline" disabled={!profileJson} onClick={profileDownload}>Export JSON</Button>
        </div>
      </details>
    </Details>
    {session && <Details title="Workflow and plan">
      <label className="grid gap-1 text-xs">Deterministic local workflow
        <select className={field} value={workflow} onChange={(event) => {
          setWorkflow(event.target.value)
          if (event.target.value === "podcast-shorts") chooseAspect("9:16")
        }}>{skills.map((skill) => <option key={skill.id} value={skill.id}>{skill.name}</option>)}</select>
      </label>
      <p className="text-xs text-muted-foreground">{skills.find((item) => item.id === workflow)?.description}</p>
      <div className="flex flex-wrap gap-2 text-xs">
        <label><input type="checkbox" checked={preview} onChange={(event) => setPreview(event.target.checked)} /> Preview</label>
        <label><input type="checkbox" checked={exportVideo} onChange={(event) => setExportVideo(event.target.checked)} /> Export</label>
        <label><input type="checkbox" checked={approvals} onChange={(event) => setApprovals(event.target.checked)} /> Require checkpoints</label>
      </div>
      <details className="text-xs"><summary className="cursor-pointer">Workflow inputs</summary>
        <p className="text-muted-foreground">Supply a storyboard, saved transcript ID, music asset ID or other recipe parameters.</p>
        <textarea aria-label="Workflow inputs JSON" className={field} rows={4} value={optionsJson} onChange={(event) => setOptionsJson(event.target.value)} />
      </details>
      <Button type="button" size="sm" variant="outline" disabled={busy || running || session.finalized} onClick={() => void run(draft)}>Build local draft</Button>
      {plan && <ol className="grid gap-1 text-xs">
        {plan.stages.map((stage) => {
          const receipt = status?.receipts.find((item) => item.stage_id === stage.id)
          return <li key={stage.id}><b>{stage.title}</b> · {receipt?.status ?? "draft"}{stage.approval ? " · approval required" : ""}
            {receipt?.revision != null && ` · timeline revision ${receipt.revision}`}
            {receipt?.detail && <p className="text-muted-foreground">{receipt.detail}{receipt.status === "running" && receipt.progress !== undefined && ` · ${receipt.progress}%`}</p>}
            {receipt?.shorts.map((item) => <p key={item.project_id}>Editable short · {item.name}</p>)}
          </li>
        })}
      </ol>}
      <details className="text-xs"><summary className="cursor-pointer">Inspect and edit typed plan</summary>
        <textarea aria-label="Editing plan JSON" className={field} value={planJson} rows={8} onChange={(event) => { setPlanJson(event.target.value); setValidation(null) }} />
      </details>
      {validation && <div className="grid gap-1 text-xs" role="status">
        <b>{validation.valid ? "Dry run passed" : "Dry run found problems"}</b>
        <p>{validation.stage_count} stages · {validation.edit_count} edits · {time(validation.duration_us)}</p>
        {validation.findings.map((item, index) => <p key={index}>{item.level} · {item.message}</p>)}
        {validation.compatibility && Object.entries(validation.compatibility).map(([key, values]) =>
          <p key={key}><b>{key}</b> · {values.join(" ") || "None reported"}</p>)}
      </div>}
      {feedback && <p className="text-xs">Saving this plan will attach the current feedback to the new version.</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="outline" disabled={busy || !planJson} onClick={() => void run(async () => {
          setValidation(await directorRequest<Validation>(`${activeRoot}/dry-run`, "POST", { plan: JSON.parse(planJson) }))
        })}>Dry run</Button>
        <Button type="button" size="sm" variant="outline" disabled={busy || running || !planJson || session.finalized} onClick={() => void run(install)}>Save plan</Button>
      </div>
    </Details>}
    {status?.plan_id && <section className={stack} aria-label="Plan progress">
      <p role="status" className="text-sm font-medium">{status.status.replaceAll("-", " ")}{status.detail && ` · ${status.detail}`}</p>
      <div className="flex flex-wrap gap-2">
        {status.status === "draft" && <Button type="button" size="sm" disabled={busy} onClick={() => void run(() => command("execute"))}>Execute plan</Button>}
        {(running || !!pending) && <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void run(() => command("cancel"))}>Cancel</Button>}
        {(["cancelled", "failed", "interrupted"].includes(status.status) || pending?.approved) &&
          <Button type="button" size="sm" disabled={busy} onClick={() => void run(() => command("resume"))}>Resume plan</Button>}
        {status.status === "succeeded" && <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void run(() => command("finalize"))}>Finalize session</Button>}
      </div>
      {pending && !pending.approved && <div className="grid gap-2 rounded-md border p-2">
        <p className="text-xs font-semibold">User approval requested</p>
        <Button type="button" size="sm" disabled={busy} onClick={() => void run(() => approveStage(false))}>Approve stage and continue</Button>
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void run(() => approveStage(true))}>Grant approval to agent</Button>
        {stageToken && <textarea aria-label="Stage approval token" className={field} readOnly value={stageToken} rows={2} />}
      </div>}
    </section>}
    {!!renderItems.length && <Details title="Previews and technical quality">
      {[...renderItems].reverse().slice(0, historyShown).map((item) => <RenderCard key={item.id} root={activeRoot} render={item} canCompare={!!session?.versions.some(({ plan }) => plan.profile_id)} onError={setError} />)}
      {historyShown < renderItems.length && <Button type="button" size="sm" variant="outline" onClick={() => setHistoryShown(historyShown + 2)}>Show earlier renders</Button>}
    </Details>}
    {session && !!session.versions.length && <Details title="Refinement and plan history">
      <label className="grid gap-1 text-xs">Feedback for the next plan
        <textarea className={field} rows={3} value={feedback} onChange={(event) => setFeedback(event.target.value)} />
      </label>
      <label className="grid gap-1 text-xs">Preview version
        <select className={field} value={feedbackPreview} onChange={(event) => setFeedbackPreview(event.target.value)}>
          <option value="">General feedback</option>
          {renderItems.filter((item) => item.preview && item.report).map((item) => <option key={item.id} value={item.id}>Timeline revision {item.revision}</option>)}
        </select>
      </label>
      <ol className="grid gap-2 text-xs">{session.versions.map(({ plan: prior, status: outcome }, index) => <li key={prior.id}>
        Version {index + 1} · base revision {prior.target_revision} · {outcome}
        <details><summary className="cursor-pointer">Plan JSON</summary><pre className="max-h-40 overflow-auto">{pretty(prior)}</pre></details>
      </li>)}</ol>
      {session.feedback.map((item, index) => <p className="text-xs" key={index}>{item.text}</p>)}
    </Details>}
    <Details title="Connect Claude Code or Codex">
      {session && <textarea aria-label="Agent handoff" readOnly className={field} rows={3}
        value={`Use Reelio MCP for project ${project.id}, Director session ${session.id}. Read compact project context, then propose and dry-run an editing plan. Wait at approval checkpoints.`} />}
      <AgentSetup />
    </Details>
    <details className={stack} data-skills>
      <summary className="cursor-pointer text-sm font-semibold">Individual editing skills</summary>
      {children}
    </details>
    {error && <p role="alert" className="break-words rounded-md border border-destructive p-2 text-xs">{error}</p>}
  </section>
}
