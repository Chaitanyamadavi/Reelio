import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { request } from "@/lib/projects"
import { describe, type Draft } from "@/lib/shorts"

export type SpeechRun = {
  id: string
  workflow: { tasks: {id: string; action: {model?: string}}[] }
  status: string
  tasks: Record<string, { message: string; status: string; artifact?: { segments?: { text: string }[] } }>
}

type Props = {
  job?: SpeechRun
  setJob: (job: SpeechRun) => void
  draft: Draft
  disabled: boolean
  preset: string
  apply: (body: object) => Promise<boolean>
}

export default function ShortCaptions({draft: {candidate, short}, disabled, preset, apply, job, setJob}: Props) {
  const [model, choose] = useState(job?.workflow.tasks.find(t => t.id === "analysis")?.action.model ?? "tiny")
  const [error, fail] = useState("")
  const [busy, setBusy] = useState(false)
  const root = `/${short.project_id}/workflows`
  const path = root + "/" + job?.id
  const running = job?.status === "running" || job?.status === "cancelling"
  const segments = job?.tasks.analysis.artifact?.segments

  useEffect(() => {
    if (!running || busy || error) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      request<SpeechRun>(path, {signal:controller.signal}).then(setJob).catch(e => {
        if (!controller.signal.aborted) fail(describe(e))
      })
    }, 650)
    return () => { clearTimeout(timer); controller.abort() }
  }, [job, path, running, busy, error, setJob])

  async function send(url: string, body?: object) {
    setBusy(true)
    fail("")
    try {
      setJob(await request<SpeechRun>(url, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)}))
    } catch (e) {
      fail(describe(e))
    } finally {
      setBusy(false)
    }
  }

  const start = () => send(root + "/media", {
    request_id: crypto.randomUUID(), revision:short.revision, asset_id:candidate.asset_id,
    action: {kind:"clip_speech", model, start_us:candidate.start_us, end_us:candidate.end_us},
  })
  return <fieldset disabled={busy || disabled} className="grid gap-2 rounded-xl border p-3 text-sm">
    <legend>Local clip captions</legend>
    {error && <p role="alert">{error}</p>}
    {job?.status === "failed" && <p role="alert">{Object.values(job.tasks).find(t => t.status === "failed")?.message}</p>}
    {running || job?.status === "approval" ? <div className="shorts-actions">
      {running && <span role="status">{job.tasks.analysis.message || "Preparing clip audio…"}</span>}
      {running && error && <Button size="sm" onClick={() => fail("")}>Reconnect</Button>}
      {job.status === "approval" && <Button size="sm" onClick={() => send(path + "/tasks/analysis/approve")}>Approve transcription · Whisper {model}</Button>}
      <Button size="sm" variant="outline" onClick={() => send(path + "/control/cancel")}>Cancel transcription</Button>
    </div> : <>
      {segments && <p className="max-h-32 overflow-auto">{segments.map(s => s.text).join(" ") || "No speech detected."}</p>}
      <div className="shorts-actions">
        <label>Whisper <select value={model} onChange={e => choose(e.target.value)}>{["tiny","base","small"].map(m => <option key={m}>{m}</option>)}</select></label>
        <Button size="sm" variant="outline" onClick={start}>Transcribe this short</Button>
        {!!segments?.length && <Button size="sm" onClick={() => apply({run_id:job?.id,preset})}>Add editable captions</Button>}
      </div>
      <small>Only this source range is transcribed. Requires a cached local model.</small>
    </>}
  </fieldset>
}
