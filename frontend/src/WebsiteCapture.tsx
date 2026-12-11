import { useEffect, useRef, useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { assetUrl, request, type Project, type RenderMode } from "@/lib/projects"
import { scenePost } from "@/lib/scene"

type CaptureStatus = {
  id: string
  status: "queued" | "running" | "succeeded" | "cancelled" | "failed"
  stage: string; progress: number; assets: string[]; error: string | null
  brand: { colours: string[]; fonts: string[] } | null
}

const field = "w-full min-w-0 rounded-md border bg-background p-2 text-sm"
const failure = (error: unknown) => error instanceof Error ? error.message : "Website capture could not start."

export default function WebsiteCapture({ project, mode, onUseAsset, onUsePalette }: {
  project: Project; mode: RenderMode; onUseAsset: (id: string) => void; onUsePalette: (colours: string[]) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [kind, setKind] = useState("screenshot")
  const [viewport, setViewport] = useState("desktop")
  const [job, setJob] = useState<CaptureStatus>()
  const [approval, setApproval] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const active = job?.status === "queued" || job?.status === "running"
  const jobId = job?.id
  const path = `/${project.id}/scenes/capture`

  useEffect(() => {
    if (!active || !jobId) return
    const controller = new AbortController()
    let timer = 0
    async function poll() {
      try {
        const next = await request<CaptureStatus>(`${path}/${jobId}`, { signal: controller.signal })
        if (controller.signal.aborted) return
        setJob(next)
        setError("")
        if (next.status !== "queued" && next.status !== "running") return
      } catch (error) {
        if (controller.signal.aborted) return
        setError(failure(error))
      }
      timer = window.setTimeout(() => void poll(), 1000)
    }
    timer = window.setTimeout(() => void poll(), 600)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [active, jobId, path])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const forAgent = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "agent"
    setBusy(true)
    setApproval("")
    setError("")
    try {
      const raw = String(form.get("actions") ?? "").trim()
      const actions: unknown = raw ? JSON.parse(raw) : []
      if (!Array.isArray(actions)) throw new Error("Enter a JSON array of interaction steps.")
      const steps = kind === "record"
        ? [{ operation: "record", duration_ms: Number(form.get("duration")) * 1000, actions }]
        : [...actions, ...(kind === "brand" ? [] : [{ operation: "screenshot", selector: form.get("selector") || undefined, full_page: form.has("full") }])]
      const { approval_id } = await scenePost<{ approval_id: string }>(project.id, "/capture/approvals", {
        url: form.get("url"), kind, mode, steps,
        viewport: { preset: viewport, width: viewport === "custom" ? Number(form.get("width")) : undefined,
          height: viewport === "custom" ? Number(form.get("height")) : undefined },
      }, { "X-Reelio-Capture-Consent": "approved" })
      if (forAgent) setApproval(approval_id)
      else setJob(await scenePost<CaptureStatus>(project.id, "/capture", { approval_id, kind }))
      dialog.current?.close()
    } catch (error) { setError(failure(error)) }
    finally { setBusy(false) }
  }

  return <details className="scene-section">
    <summary>Website capture</summary>
    <Button type="button" size="sm" variant="outline" disabled={active || busy} onClick={() => dialog.current?.showModal()}>Configure capture</Button>
    <dialog ref={dialog} className="capture-dialog" aria-labelledby="capture-dialog-title">
      <div className="flex items-center justify-between gap-2">
        <h3 id="capture-dialog-title" className="text-base font-semibold">Website capture settings</h3>
        <Button type="button" size="sm" variant="ghost" onClick={() => dialog.current?.close()}>Close</Button>
      </div>
      <form className="grid gap-2" onSubmit={(event) => void submit(event)}>
      <p className="text-xs text-muted-foreground">Capture reads the listed website origins. External fonts and images may be omitted.</p>
      <label>Authorized website URL<input className={field} name="url" type="url" required placeholder="https://example.com" /></label>
      <div className="grid grid-cols-2 gap-2">
        <label>Capture<select className={field} value={kind} onChange={(event) => setKind(event.target.value)}>
          <option value="screenshot">Screenshot</option><option value="element">Element</option><option value="record">Recording</option><option value="brand">Brand samples</option>
        </select></label>
        <label>Viewport<select className={field} value={viewport} onChange={(event) => setViewport(event.target.value)}>
          <option value="desktop">Desktop</option><option value="mobile">Mobile</option><option value="custom">Custom</option>
        </select></label>
      </div>
      {viewport === "custom" && <div className="grid grid-cols-2 gap-2">
        <label>Width<input name="width" className={field} type="number" min={240} max={1920} defaultValue={1280} required /></label>
        <label>Height<input name="height" className={field} type="number" min={240} max={1200} defaultValue={720} required /></label>
      </div>}
      {kind === "element" && <label>CSS selector<input className={field} name="selector" required placeholder="#feature" maxLength={240} /></label>}
      {kind === "screenshot" && <label><input type="checkbox" name="full" /> Full page</label>}
      {kind === "record" && <label>Recording length (s)<input className={field} name="duration" type="number" min={1} max={12} defaultValue={4} required /></label>}
      <details><summary>Interaction sequence</summary>
        <label>Steps (JSON)<textarea className={field} name="actions" rows={3} placeholder={'[{"operation":"scroll","pixels":400,"ms":600}]'} /></label>
      </details>
      <label className="flex gap-2 items-start"><input className="mt-1" type="checkbox" required /> I approve this website and the actions above, including any clicks.</label>
      <div className="scene-buttons">
        <Button size="sm" disabled={busy || active}>Approve and capture</Button>
        <Button size="sm" variant="outline" value="agent" disabled={busy || active}>Approve for agent</Button>
      </div>
      {error && <p role="alert" className="text-destructive">{error}</p>}
      </form>
    </dialog>
    {approval && <label>Single-use approval ID (expires in 3 minutes)<input className={field} readOnly value={approval} onFocus={(event) => event.currentTarget.select()} /></label>}
    {job && <p role="status">{job.stage}{active && ` · ${job.progress}%`}</p>}
    {active && jobId && <Button type="button" size="sm" variant="outline" onClick={() => void request<CaptureStatus>(`${path}/${jobId}`, { method: "DELETE" }).catch((error) => setError(failure(error)))}>Cancel capture</Button>}
    {(error || job?.error) && <p role="alert" className="text-destructive">{error || job?.error}</p>}
    {job?.assets.length ? <div className="grid gap-2">{job.assets.map((id, index) => <div className="scene-buttons" key={id}>
      <a href={assetUrl(project.id, id)} target="_blank" rel="noreferrer">Open capture {index + 1}</a>
      <Button type="button" size="sm" variant="secondary" onClick={() => onUseAsset(id)}>Use in template</Button>
    </div>)}</div> : null}
    {!!job?.brand?.colours.length && <div className="grid gap-2">
      <div className="flex gap-1 flex-wrap">{job.brand.colours.map((colour) => <span key={colour} title={colour} aria-label={colour} className="size-5 rounded border" style={{ background: colour }} />)}</div>
      {!!job.brand.fonts.length && <p>Candidate fonts · {job.brand.fonts.join(", ")}</p>}
      <Button type="button" size="sm" variant="secondary" onClick={() => onUsePalette(job.brand!.colours)}>Use colours in brand settings</Button>
    </div>}
  </details>
}
