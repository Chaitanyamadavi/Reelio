import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import type { MediaAsset } from "@/lib/projects"
import { seconds } from "@/lib/time"
import { roles, type Role } from "@/lib/production"

type Profile = { id: string; enabled: boolean; capabilities: string[] }
type Assignment = { profile: string; capability: string }
export type Production = {
  instruction: string; sources: string[]; autonomy: string; refinement_limit: number
  models: Record<string, Assignment>
}

const field = "w-full min-w-0 rounded-lg border bg-background p-2"
function Assignments({ planOnly, version }: { planOnly: boolean; version: number }) {
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [error, setError] = useState(false)
  useEffect(() => {
    const c = new AbortController()
    void fetch("/api/models", { signal: c.signal, cache: "no-store" })
      .then(response => response.json()).then(({ settings }) => {
        if (!c.signal.aborted) { setProfiles(settings.profiles); setError(false) }
      }).catch(() => { if (!c.signal.aborted) setError(true) })
    return () => c.abort()
  }, [version])
  return <details>
    <summary className="cursor-pointer font-medium">Models by role</summary>
    <p className="my-2 text-muted-foreground">Local rules run by default. Review the brief and any shared measurements before approving each model request.</p>
    {error && <p role="alert">Could not load model profiles. Local rules are available.</p>}
    <div className="grid gap-2 sm:grid-cols-2">
      {Object.entries(roles).map(([role, label]) => (role !== "publishing" || !planOnly) && <label key={role}>{label}
        <select name={role} className={field}>
          <option value="">Local rules</option>
          {profiles.filter(p => p.enabled).flatMap(p => p.capabilities.filter(c =>
            c === "reasoning" || (c === "summary" && ["story", "publishing"].includes(role))
          ).map(c => <option key={p.id + c} value={p.id + ":" + c}>{p.id} · {c}</option>))}
        </select>
      </label>)}
    </div>
  </details>
}

export function ProductionForm({ videos, submit, busy, version }: {
  videos: MediaAsset[]; submit: (spec: Production) => Promise<boolean>; busy: boolean; version: number
}) {
  const [open, setOpen] = useState(false)
  const [autonomy, setAutonomy] = useState("guided")
  const [sources, setSources] = useState([videos[0].id])
  async function start(form: HTMLFormElement) {
    const data = new FormData(form)
    const models: Production["models"] = {}
    for (const role of Object.keys(roles)) {
      if (!data.get(role)) continue
      const [profile, capability] = String(data.get(role)).split(":")
      models[role] = { profile, capability }
    }
    if (await submit({ instruction: String(data.get("instruction")), sources, autonomy,
      refinement_limit: Number(data.get("limit")), models })) setOpen(false)
  }
  return <details open={open} onToggle={e => { if (e.target === e.currentTarget) setOpen(e.currentTarget.open) }} className="rounded-xl border bg-card p-3">
    <summary className="cursor-pointer font-semibold">New AI Director production</summary>
    {open && <form className="mt-3 grid gap-3" onSubmit={e => { e.preventDefault(); void start(e.currentTarget) }}>
      <label>Production brief<textarea required name="instruction" rows={3} maxLength={2000} className={field}
        placeholder={'Make a cinematic 4-second cut titled "Dawn Ride" with clear audio.'} /></label>
      <fieldset className="grid gap-1">
        <legend className="font-medium">Choose up to four videos in story order</legend>
        <div className="grid max-h-36 gap-1 overflow-auto">
          {videos.map(v => <label key={v.id} className="break-all">
            <input type="checkbox" checked={sources.includes(v.id)} disabled={!sources.includes(v.id) && sources.length === 4}
              onChange={e => setSources(e.target.checked ? [...sources, v.id] : sources.filter(id => id !== v.id))} />
            {sources.includes(v.id) && <strong> {sources.indexOf(v.id) + 1}.</strong>} {v.filename} · {seconds(v.duration_us!)} s
          </label>)}
        </div>
      </fieldset>
      <label>Autonomy<select className={field} value={autonomy} onChange={e => setAutonomy(e.target.value)}>
        <option value="plan">Plan only · stop after validation</option>
        <option value="guided">Guided · review story before editing</option>
        <option value="assisted">Assisted · prepare the edit for review</option>
      </select></label>
      <label>Title refinement limit<select className={field} name="limit" defaultValue="2">
        {[0, 1, 2].map(n => <option key={n}>{n}</option>)}
      </select></label>
      <Assignments planOnly={autonomy === "plan"} version={version} />
      <p>Use an empty timeline or one unedited source clip. Replacing that clip, applying edits and exporting require editor approval.</p>
      <Button disabled={busy || !sources.length}>Start production</Button>
    </form>}
  </details>
}

type Operation = { kind: string; edit?: { operation: string; asset_id: string; source_start_us: number; source_end_us: number }
  element?: { text: string; end_us: number; style: { font_size: number } } }
type Review = { role: "quality"; refinements: string[]; plan: {
  brief: { duration_us: number; visuals: string; audio: Record<string, unknown> }
  stages: { action: { operations: Operation[] } }[]
}; validation: { findings: { message: string }[] } }

export function AgentResult({ data, assets }: {
  data: { summary?: string; profile?: string; tools?: string[]; output?: unknown }; assets: MediaAsset[]
}) {
  const result = data.output as {
    role: Role | "inspection"
    beats?: { purpose: string; duration_us: number; cue: { asset_id: string }; line?: string }[]
    report?: { findings: { message: string }[] }
    description?: string
  }
  const review = result.role === "quality" ? data.output as Review : undefined
  const brief = review?.plan.brief
  return <>
    <p className="break-words">{data.summary}</p>
    {result.beats && <ol className="grid gap-2">
      {result.beats.map(beat => <li key={beat.cue.asset_id} className="rounded-lg bg-muted p-2 break-words">
        <strong>{assets.find(a => a.id === beat.cue.asset_id)?.filename} · {seconds(beat.duration_us)} s</strong>
        <p>{beat.purpose}</p>
        {beat.line && <p>Suggested line · “{beat.line}”</p>}
      </li>)}
    </ol>}
    {result.description && <p className="break-words">{result.description}</p>}
    {review && brief && <div className="grid gap-1 rounded-lg bg-muted p-3">
      <strong>Proposed timeline · {seconds(brief.duration_us)} s</strong>
      {review.plan.stages[0].action.operations.map(({ edit, element }, i) =>
        <p key={i} className="break-words">{edit ? edit.operation === "delete" ? "Replace the current full-length clip" :
          `${assets.find(a => a.id === edit.asset_id)?.filename ?? edit.asset_id} · ${seconds(edit.source_start_us)}–${seconds(edit.source_end_us)} s` :
          element ? `“${element.text}” · ${element.style.font_size} px · ${seconds(element.end_us)} s` :
          `Grade ${brief.visuals} · Audio ${Object.keys(brief.audio).filter(k => brief.audio[k] === true).join(", ") || "original"}`}</p>)}
      {review.refinements.map(change => <p key={change}>{change}</p>)}
      {review.validation.findings.map((f, i) => <p key={i}>{f.message}</p>)}
    </div>}
    {result.report?.findings.map((f, i) => <p key={i}>{f.message}</p>)}
    <small>{[data.profile ?? "Local rules", ...(data.tools ?? [])].join(" · ")}</small>
    <details><summary className="cursor-pointer">Agent output</summary>
      <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(data.output, null, 2)}</pre>
    </details>
  </>
}
