import { useEffect, useState, type FormEvent } from "react"
import ExportPanel from "@/ExportPanel"
import MotionEditor from "@/MotionEditor"
import TypographyEditor from "@/TypographyEditor"
import { seconds, timestamp } from "@/lib/time"
import { Button } from "@/components/ui/button"
import { editTimeline, loadTimeline, type Clip, type CutEdit, type Project, type TimelineState } from "@/lib/projects"

const inputClass = "h-9 min-w-0 rounded-md border bg-background px-2 text-sm disabled:opacity-50"
const duration = (clip: Clip) => clip.source_end_us - clip.source_start_us
const endTime = (clip: Clip) => clip.timeline_start_us + duration(clip)

function ClipControls({
  clip, busy, submit,
}: { clip: Clip; busy: boolean; submit: (build: () => CutEdit) => void }) {
  function formEdit(event: FormEvent<HTMLFormElement>, build: (fields: FormData) => CutEdit) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    submit(() => build(fields))
  }

  return (
    <fieldset disabled={busy} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-3">
      <legend className="px-1 text-sm font-medium">Selected clip</legend>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "trim", clip_id: clip.id,
        source_start_us: timestamp(fields, "start"), source_end_us: timestamp(fields, "end"),
      }))}>
        <label className="grid gap-1 text-xs">Source start (s)
          <input className={inputClass} name="start" inputMode="decimal" required defaultValue={seconds(clip.source_start_us)} />
        </label>
        <label className="grid gap-1 text-xs">Source end (s)
          <input className={inputClass} name="end" inputMode="decimal" required defaultValue={seconds(clip.source_end_us)} />
        </label>
        <Button variant="secondary">Trim</Button>
      </form>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "split", clip_id: clip.id, timeline_time_us: timestamp(fields, "split"),
      }))}>
        <label className="grid gap-1 text-xs">Split at timeline time (s)
          <input className={inputClass} name="split" inputMode="decimal" required defaultValue={seconds(clip.timeline_start_us + Math.floor(duration(clip) / 2))} />
        </label>
        <Button variant="secondary">Split</Button>
      </form>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "move", clip_id: clip.id, timeline_start_us: timestamp(fields, "position"),
      }))}>
        <label className="grid gap-1 text-xs">Timeline start (s)
          <input className={inputClass} name="position" inputMode="decimal" required defaultValue={seconds(clip.timeline_start_us)} />
        </label>
        <Button variant="secondary">Move</Button>
      </form>
      <div className="flex flex-wrap gap-2 sm:col-span-3">
        <Button type="button" variant="secondary" onClick={() => submit(() => ({ operation: "delete", clip_id: clip.id }))}>Delete</Button>
        <Button type="button" variant="secondary" onClick={() => submit(() => ({ operation: "ripple_delete", clip_id: clip.id }))}>Ripple delete</Button>
      </div>
    </fieldset>
  )
}

export default function TimelineEditor({ project }: { project: Project }) {
  const { id, assets } = project
  const [state, setState] = useState<TimelineState | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [selectedId, setSelectedId] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [typographyOpen, setTypographyOpen] = useState(false)
  const [motionOpen, setMotionOpen] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    let loaded = false

    async function refreshTimeline(initial = false) {
      try {
        const next = await loadTimeline(id, controller.signal)
        if (!controller.signal.aborted) {
          setState((current) => !current || next.revision > current.revision ? next : current)
          if (!loaded) setError("")
          loaded = true
        }
      } catch (error) {
        if (initial && !controller.signal.aborted) {
          setError(error instanceof Error ? error.message : "Could not load the timeline.")
        }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void refreshTimeline(), 2000)
      }
    }

    void refreshTimeline(true)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [id, attempt])

  async function submit(build: () => CutEdit | "undo" | "redo") {
    if (!state || busy) return
    setError("")
    setBusy(true)
    try {
      const updated = await editTimeline(id, state.revision, build())
      setState((current) => !current || updated.revision >= current.revision ? updated : current)
    } catch (error) {
      setError(error instanceof Error ? error.message : "The timeline edit failed.")
    } finally {
      setBusy(false)
    }
  }

  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const asset = assets.find(({ id }) => id === fields.get("asset"))
    const trackId = String(fields.get("track") || "")
    if (!asset) return
    void submit(() => ({
      operation: "add", asset_id: asset.id,
      track_id: trackId || undefined,
      source_end_us: asset.kind === "image" ? 3_000_000 : undefined,
    }))
  }

  const tracks = state?.timeline.tracks ?? []
  const clips = tracks.flatMap((track) => track.clips)
  const selected = clips.find((clip) => clip.id === selectedId)
  const span = clips.reduce((maximum, clip) => Math.max(maximum, endTime(clip)), 0)
  const filename = (assetId: string) => assets.find(({ id }) => id === assetId)?.filename ?? "Imported clip"

  return (
    <section aria-labelledby="timeline-heading" className="space-y-4 border-t pt-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h4 id="timeline-heading" className="font-semibold">Timeline</h4>
        <div className="flex gap-2">
          <Button type="button" variant="secondary" disabled={busy || !state?.can_undo} onClick={() => void submit(() => "undo")}>Undo</Button>
          <Button type="button" variant="secondary" disabled={busy || !state?.can_redo} onClick={() => void submit(() => "redo")}>Redo</Button>
        </div>
      </div>
      {error && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{error}</p>
          <Button type="button" variant="secondary" disabled={busy} onClick={() => {
            setState(null)
            setError("")
            setAttempt((current) => current + 1)
          }}>Reload timeline</Button>
        </div>
      )}
      {!state && !error && <p className="text-sm text-muted-foreground">Loading timeline…</p>}
      {state && (
        <>
          {assets.length > 0 && (
            <form onSubmit={add} className="flex flex-wrap items-end gap-2">
              <label className="grid gap-1 text-xs">Media to add
                <select name="asset" className={inputClass} defaultValue="" required disabled={busy}>
                  <option value="">Select media</option>
                  {assets.map((asset) => (
                    <option key={asset.id} value={asset.id} disabled={asset.kind !== "image" && asset.duration_us === null}>
                      {asset.filename}
                    </option>
                  ))}
                </select>
              </label>
              {tracks.length > 1 && (
                <label className="grid gap-1 text-xs">Track
                  <select name="track" className={inputClass} disabled={busy}>
                    {tracks.map((track) => <option key={track.id} value={track.id}>{track.name}</option>)}
                  </select>
                </label>
              )}
              <Button disabled={busy}>Add to timeline</Button>
            </form>
          )}
          {tracks.length === 0 ? (
            <p className="rounded-lg border p-4 text-sm text-muted-foreground">Add media to start the timeline.</p>
          ) : (
            <div className="overflow-x-auto">
              <div className="min-w-72 space-y-2">
                <div className="flex justify-between text-xs text-muted-foreground"><span>0 s</span><span>{seconds(span)} s</span></div>
                {tracks.map((track) => (
                  <div key={track.id}>
                    <p className="mb-1 text-xs text-muted-foreground">{track.name}</p>
                    <div className="relative h-10 rounded-md border bg-background">
                      {track.clips.map((clip) => (
                        <button
                          key={clip.id}
                          type="button"
                          aria-pressed={selectedId === clip.id}
                          aria-label={`${filename(clip.asset_id)} at ${seconds(clip.timeline_start_us)} seconds on ${track.name}`}
                          title={filename(clip.asset_id)}
                          onClick={() => setSelectedId(clip.id)}
                          className="absolute inset-y-1 truncate rounded-sm bg-secondary px-1 text-left text-xs aria-pressed:bg-primary aria-pressed:text-primary-foreground focus-visible:z-10"
                          style={{ left: `${100 * clip.timeline_start_us / span}%`, width: `${100 * duration(clip) / span}%` }}
                        >{filename(clip.asset_id)}</button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {selected && <ClipControls key={`${selected.id}:${state.revision}`} clip={selected} busy={busy} submit={(action) => void submit(action)} />}
        </>
      )}
      <details className="space-y-4 border-t pt-4" onToggle={(event) => setTypographyOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Typography</summary>
        {typographyOpen && <TypographyEditor project={project} span={span} revision={state?.revision} onEdited={() => setAttempt((current) => current + 1)} />}
      </details>
      <details className="space-y-4 border-t pt-4" onToggle={(event) => setMotionOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Motion</summary>
        {motionOpen && <MotionEditor project={project} timeline={state?.timeline} span={span} revision={state?.revision} onEdited={() => setAttempt((current) => current + 1)} />}
      </details>
      <ExportPanel projectId={id} revision={state?.revision ?? 0} enabled={!!state && clips.length > 0 && !busy} />
    </section>
  )
}
