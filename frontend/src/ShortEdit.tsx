import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { loadTimeline, type Timeline } from "@/lib/projects"
import { describe, type Draft } from "@/lib/shorts"

export default function ShortEdit({draft, save, disabled}: {
  draft: Draft; save: (body:object) => Promise<boolean>; disabled: boolean
}) {
  const [timeline, setTimeline] = useState<Timeline>()
  const [error, setError] = useState("")
  const {short} = draft
  useEffect(() => {
    const controller = new AbortController()
    loadTimeline(short.project_id, controller.signal).then(state => {
      if (state.revision !== short.revision) throw new Error("This timeline changed. Run generation again to reload your saved edits.")
      setTimeline(state.timeline)
    }).catch(error => { if (!controller.signal.aborted) setError(describe(error)) })
    return () => controller.abort()
  }, [short.project_id, short.revision])
  if (error) return <p role="alert">{error}</p>
  if (!timeline) return <p role="status">Loading timeline…</p>
  const clips = timeline.tracks[0]?.clips
  if (clips?.length !== 1 || timeline.scenes?.length) return <p>Open timeline to edit a multi-scene cut.</p>
  const {source_start_us:start,source_end_us:end} = clips[0]
  const cues = timeline.text?.filter(c => c.asset_id === clips[0].asset_id && c.start_us < end && c.end_us > start) ?? []
  return <form className="short-edit" onSubmit={e => {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const corrections = Object.fromEntries(cues.filter(c => data.get(c.id) !== c.text).map(c => [c.id,data.get(c.id)]))
    void save({start_us:Math.round(Number(data.get("start"))*1e6),end_us:Math.round(Number(data.get("end"))*1e6), corrections})
  }}>
    <div className="shorts-actions">
      {(["start","end"] as const).map(field => <label key={field}>{field === "start" ? "Start" : "End"} (s)
        <input name={field} type="number" min={start/1e6} max={end/1e6} required step="0.000001" defaultValue={(field === "start" ? start : end)/1e6}/>
      </label>)}
    </div>
    {cues.map(c => <label key={c.id}>Caption at {((c.start_us-start)/1e6).toFixed(2)} s
      <input name={c.id} required defaultValue={c.text}/>
    </label>)}
    <Button size="sm" disabled={disabled}>Save edits</Button>
  </form>
}
