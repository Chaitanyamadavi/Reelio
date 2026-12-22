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
  const [trim, setTrim] = useState<{start?: number; end?: number}>({})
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
  if (clips?.length !== 1 || timeline.scenes?.length) return <p>Choose Open in Editor to edit a multi-scene cut.</p>
  const {source_start_us:start,source_end_us:end} = clips[0]
  const remaining = (trim.end ?? end) - (trim.start ?? start)
  const minimum = short.minimum_us ?? 0
  const tooShort = remaining < minimum
  const cues = timeline.text?.filter(c => c.asset_id === clips[0].asset_id && c.start_us < end && c.end_us > start) ?? []
  return <form className="short-edit" onSubmit={e => {
    e.preventDefault()
    if (tooShort) return
    const data = new FormData(e.currentTarget)
    const corrections = Object.fromEntries(cues.filter(c => data.get(c.id) !== c.text).map(c => [c.id,data.get(c.id)]))
    void save({start_us:Math.round(Number(data.get("start"))*1e6),end_us:Math.round(Number(data.get("end"))*1e6), corrections})
  }}>
    <div className="shorts-actions">
      {(["start","end"] as const).map(field => <label key={field}>{field === "start" ? "Start" : "End"} (s)
        <input name={field} type="number" min={start/1e6} max={end/1e6} required step="0.000001"
          onChange={event => setTrim({...trim, [field]: Math.round(event.target.valueAsNumber*1e6)})}
          defaultValue={(field === "start" ? start : end)/1e6}/>
      </label>)}
    </div>
    <output aria-live="polite" className={tooShort ? "trim-error" : ""}>
      {Number.isFinite(remaining) && remaining > 0 ? (Math.floor(remaining/1000)/1000).toFixed(3) + " s" : "Choose a valid range"}
      {minimum > 0 && (tooShort ? " · Keep at least 15 seconds of footage" : " · 15 s minimum")}
    </output>
    {cues.map(c => <label key={c.id}>Caption at {((c.start_us-start)/1e6).toFixed(2)} s
      <input name={c.id} required defaultValue={c.text}/>
    </label>)}
    <Button size="sm" disabled={disabled || tooShort}>Save edits</Button>
  </form>
}
