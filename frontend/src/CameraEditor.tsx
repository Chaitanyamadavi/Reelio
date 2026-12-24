import { useEffect, useRef, useState, type FormEvent } from "react"
import ExportPanel from "@/ExportPanel"
import { Button } from "@/components/ui/button"
import {projectCanvas} from "@/lib/canvas"
import { aspects, cancelTracking, defaultPose, defaultRegion, easings, editCamera, movements, startTracking, trackingStatus,
  type Aspect, type CameraKeyframe, type Ease, type Framing, type Region, type TrackingJob, type TrackingSettings } from "@/lib/camera"
import { startCameraPreview, type Project, type RenderMode, type TimelineState } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"

const field = "min-w-0 rounded-md border bg-background px-2 py-1.5 text-sm"
const presets = [
  "clean-talking-head", "dynamic-podcast", "cinematic-push-in", "beat-synced-montage",
  "vertical-shorts", "product-focus", "minimal-documentary",
]
const label = (value: string) => value.replace(/(^|-)([a-z])/g, (_, start, letter: string) => (start ? " " : "") + letter.toUpperCase())
const terminal = (job: TrackingJob) => job.status !== "queued" && job.status !== "running"

function Value({ name, title, initial, min, max, step = "any" }: { name: string; title: string; initial: number; min: number; max?: number; step?: string }) {
  return <label className="audio-field">{title}<input type="number" className={field} name={name}
    defaultValue={initial} min={min} max={max} step={step} required /></label>
}

function keyframes(text: string): CameraKeyframe[] {
  return text.split("\n").filter((line) => line.trim()).map((line) => {
    const [offset, x, y, zoom, rotation, easing = "ease_in_out", extra] = line.split(",").map((value) => value.trim())
    if (!offset || !x || !y || !zoom || !rotation || extra !== undefined || !easings.includes(easing as Ease)) {
      throw new Error("Use seconds, horizontal position, vertical position, zoom, rotation and optional easing.")
    }
    const timing = new FormData()
    timing.set("offset", offset)
    return { offset_us: timestamp(timing, "offset"), x: Number(x), y: Number(y), zoom: Number(zoom), rotation: Number(rotation), easing: easing as Ease }
  })
}

function regionFrom(form: FormData): Region {
  return { x: Number(form.get("region-x")), y: Number(form.get("region-y")),
    width: Number(form.get("region-w")), height: Number(form.get("region-h")) }
}

function RegionFields({ region }: { region: Region }) {
  return <div className="audio-fields">
    <Value name="region-x" title="Crop left" initial={region.x} min={0} max={0.95} />
    <Value name="region-y" title="Crop top" initial={region.y} min={0} max={0.95} />
    <Value name="region-w" title="Crop width" initial={region.width} min={0.05} max={1} />
    <Value name="region-h" title="Crop height" initial={region.height} min={0.05} max={1} />
  </div>
}

export default function CameraEditor({ project, state, selectedId, mode, onEdited }: {
  project: Project; state: TimelineState; selectedId?: string; mode: RenderMode; onEdited: (next: TimelineState) => void
}) {
  const [clipId, setClipId] = useState(selectedId || "")
  const [framing, setFraming] = useState<Framing>("center")
  const [aspect, setAspect] = useState<Aspect>(()=>{const a=state.timeline.canvas?.aspect;return a&&a!=="original"&&a!=="custom"?a:state.timeline.output_aspect_ratio??"9:16"})
  const [subjectId, setSubjectId] = useState(0)
  const [job, setJob] = useState<TrackingJob>()
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")
  const [error, setError] = useState("")
  const operation = useRef<AbortController | null>(null)
  const analyzedRegion = useRef<Region | undefined>(undefined)
  const clips = (state.timeline.tracks[0]?.clips ?? []).filter((clip) => project.assets.some((asset) => asset.id === clip.asset_id && asset.kind === "video"))
  const clip = clips.find((item) => item.id === clipId) ?? clips[0]
  const active = state.timeline.camera?.find((effect) => effect.clip_id === clip?.id)
  const dimensions = projectCanvas(project,state.timeline)
  const relevant = job && clip && job.asset_id === clip.asset_id
    && job.start_us === clip.source_start_us && job.end_us === clip.source_end_us ? job : undefined

  useEffect(() => () => operation.current?.abort(), [])

  async function operationRun(work: (controller: AbortController) => Promise<void>) {
    if (operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setBusy(true)
    setError("")
    setMessage("")
    try { await work(controller) }
    catch (problem) { if (!controller.signal.aborted) setError(problem instanceof Error ? problem.message : "Camera operation failed.") }
    finally {
      operation.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  async function edit(action: object, controller: AbortController) {
    onEdited(await editCamera(project.id, state.revision, action, controller.signal))
  }

  function submit(event: FormEvent<HTMLFormElement>, build: (form: FormData) => object) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    void operationRun((controller) => edit(build(fields), controller))
  }

  async function analyze(fields: FormData, controller: AbortController, region?: Region) {
    if (!clip) throw new Error("Choose a video clip.")
    const interval = timestamp(fields, "sample-interval")
    let next = await startTracking(project.id, {
      asset_id: clip.asset_id, start_us: clip.source_start_us, end_us: clip.source_end_us,
      interval_us: interval, mode, region,
    }, controller.signal)
    analyzedRegion.current = region
    setJob(next)
    setSubjectId(0)
    while (!terminal(next)) {
      await new Promise((resolve) => window.setTimeout(resolve, 450))
      if (controller.signal.aborted) return next
      next = await trackingStatus(project.id, next.id, controller.signal)
      setJob(next)
    }
    return next
  }

  function selectedTracking(results: TrackingJob | undefined, explicitId = subjectId): TrackingSettings | undefined {
    if (results?.status !== "succeeded") return
    const available = results.subjects.filter((subject) => subject.confidence >= 0.45)
    const chosen = results.subjects.find((subject) => subject.id === explicitId) ?? (available.length === 1 ? available[0] : undefined)
    if (chosen) return { subject_id: chosen.id, analysis_id: results.id, confidence: 0.45, smoothing: 0.7 }
  }

  function reframe(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!clip) return
    const fields = new FormData(event.currentTarget)
    void operationRun(async (controller) => {
      const follows = framing === "face" || framing === "subject"
      const region = framing === "manual" || framing === "subject" ? regionFrom(fields) : undefined
      let tracking = selectedTracking(relevant)
      const targetRegion = framing === "subject" ? region : undefined
      const needsAnalysis = follows && (!relevant || relevant.status !== "succeeded"
        || relevant.interval_us !== timestamp(fields, "sample-interval")
        || JSON.stringify(analyzedRegion.current) !== JSON.stringify(targetRegion))
      if (needsAnalysis) {
        const result = await analyze(fields, controller, targetRegion)
        if (result.status === "cancelled" || controller.signal.aborted) return
        if (result.status === "failed") throw new Error(result.error ?? "Analysis failed. Center and fit modes remain available.")
        tracking = selectedTracking(result, 0)
      }
      const stable = follows && !tracking
      await edit({ operation: "reframe", clip_id: clip.id, aspect, framing: stable ? "fit" : framing, region: framing === "manual" ? region : undefined,
        tracking: follows ? tracking : undefined }, controller)
      if (stable) setMessage("Kept a padded composition. Choose a detected subject to follow, or use center crop.")
    })
  }

  return <section className="audio-form" aria-label="Camera inspector">
    <p className="text-xs text-muted-foreground">Output {dimensions.width} × {dimensions.height}</p>
    <label className="audio-field">Picture clip<select className={field} value={clip?.id ?? ""} disabled={busy}
      onChange={(event) => { setClipId(event.target.value); setSubjectId(0); setJob(undefined) }}>
      {!clip && <option value="">Add video to the timeline</option>}
      {clips.map((item) => <option key={item.id} value={item.id}>
        {project.assets.find((asset) => asset.id === item.asset_id)?.filename} · {seconds(item.timeline_start_us)} s
      </option>)}
    </select></label>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    {message && <p role="status" className="text-muted-foreground">{message}</p>}
    {job && <div role="status" className="audio-form">
      <span>{job.stage} · {job.progress}%</span>
      {!terminal(job) && <Button variant="outline" size="sm" onClick={() => {
        void cancelTracking(project.id, job.id).catch((problem: Error) => setError(problem.message))
      }}>Cancel tracking</Button>}
      {job.error && <span>{job.error}</span>}
    </div>}
    <fieldset className="audio-form" disabled={busy}>
      <form className="audio-form" onSubmit={reframe}>
        <div className="audio-fields">
          <label className="audio-field">Output aspect<select className={field} value={aspect} onChange={(event) => setAspect(event.target.value as Aspect)}>
            {aspects.map((item) => <option key={item}>{item}</option>)}
          </select></label>
          <label className="audio-field">Framing<select className={field} value={framing} onChange={(event) => setFraming(event.target.value as Framing)}>
            <option value="center">Center crop</option><option value="face">Follow face</option>
            <option value="subject">Follow selected region</option><option value="manual">Manual crop</option><option value="fit">Fit with padding</option>
          </select></label>
        </div>
        {(framing === "manual" || framing === "subject") && <RegionFields key={clip?.id} region={active?.region ?? (framing === "subject" ? { x: 0.33, y: 0.28, width: 0.34, height: 0.44 } : defaultRegion)} />}
        {(framing === "face" || framing === "subject") && <>
          <Value name="sample-interval" title="Seconds between analysis frames" initial={0.5} min={0.1} max={2} />
          {relevant?.subjects.length ? <label className="audio-field">Subject<select className={field} value={subjectId} onChange={(event) => setSubjectId(Number(event.target.value))}>
            <option value={0}>Automatic or stable framing</option>
            {relevant.subjects.map((subject) => <option key={subject.id} value={subject.id}>Subject {subject.id} · {subject.samples} samples · {Math.round(subject.confidence * 100)} score</option>)}
          </select></label> : null}
          <Button type="button" variant="outline" size="sm" disabled={!clip} onClick={(event) => {
            const fields = new FormData(event.currentTarget.form!)
            void operationRun(async (controller) => {
              const results = await analyze(fields, controller, framing === "subject" ? regionFrom(fields) : undefined)
              if (results.status === "succeeded" && !results.subjects.length) setMessage("No reliable subjects found. Use center crop, fit, or a manual region.")
            })
          }}>Analyze subjects</Button>
        </>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={!clip}>Auto reframe</Button>
          <Button size="sm" type="button" variant="outline" onClick={() => void operationRun((controller) => edit({ operation: "aspect", aspect }, controller))}>Set aspect only</Button>
          {(state.timeline.output_aspect_ratio||state.timeline.canvas) && <Button size="sm" type="button" variant="ghost"
            onClick={() => void operationRun((controller) => edit({ operation: "aspect", aspect: null }, controller))}>Project aspect</Button>}
        </div>
      </form>
      {clip && <>
        <form className="audio-form" onSubmit={(event) => submit(event, (form) => {
          const kind = String(form.get("recipe"))
          return { operation: kind.startsWith("preset:") ? "preset" : "movement", clip_id: clip.id,
            ...(kind.startsWith("preset:") ? { preset: kind.slice(7), pacing_us: timestamp(form, "pacing") } : { primitive: kind }),
            intensity: Number(form.get("intensity")), duration_us: timestamp(form, "duration"),
            easing: form.get("easing"), framing: framing === "fit" ? "fit" : "center" }
        })}>
          <label className="audio-field">Camera recipe<select className={field} name="recipe">
            <optgroup label="Presets">{presets.map((preset) => <option key={preset} value={"preset:" + preset}>{label(preset)}</option>)}</optgroup>
            <optgroup label="Movements">{movements.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</optgroup>
          </select></label>
          <div className="audio-fields">
            <Value name="intensity" title="Intensity" initial={0.4} min={0} max={1} />
            <Value name="duration" title="Duration (s)" initial={2} min={0.001} />
            <Value name="pacing" title="Minimum spacing (s)" initial={1.8} min={0.6} max={30} />
            <label className="audio-field">Easing<select className={field} name="easing" defaultValue="ease_in_out">
              {easings.map((option) => <option key={option}>{option}</option>)}
            </select></label>
          </div>
          <Button size="sm" variant="secondary">Apply camera recipe</Button>
        </form>
        <details>
          <summary>Manual framing and keyframes</summary>
          <form className="audio-form" key={clip.id + ":" + state.revision} onSubmit={(event) => submit(event, (form) => ({
            operation: "set_transform", effect: { id: active?.id, clip_id: clip.id,
              start_us: timestamp(form, "start"), end_us: timestamp(form, "end"),
              framing: form.get("framing"), region: regionFrom(form),
              anchor_x: Number(form.get("anchor-x")), anchor_y: Number(form.get("anchor-y")),
              safe_margin: Number(form.get("safe-margin")),
              transform: { x: Number(form.get("x")), y: Number(form.get("y")), zoom: Number(form.get("zoom")), rotation: Number(form.get("rotation")) },
              keyframes: keyframes(String(form.get("keyframes") ?? "")) },
          }))}>
            <div className="audio-fields">
              <Value name="start" title="Source start (s)" initial={(active?.start_us ?? clip.source_start_us) / 1e6} min={0} />
              <Value name="end" title="Source end (s)" initial={(active?.end_us ?? clip.source_end_us) / 1e6} min={0.001} />
              <Value name="x" title="Horizontal center" initial={(active?.transform ?? defaultPose).x} min={0} max={1} />
              <Value name="y" title="Vertical center" initial={(active?.transform ?? defaultPose).y} min={0} max={1} />
              <Value name="zoom" title="Zoom" initial={active?.transform.zoom ?? 1} min={1} max={3} />
              <Value name="rotation" title="Rotation (°)" initial={active?.transform.rotation ?? 0} min={-12} max={12} />
              <Value name="anchor-x" title="Horizontal anchor" initial={active?.anchor_x ?? 0.5} min={0} max={1} />
              <Value name="anchor-y" title="Vertical anchor" initial={active?.anchor_y ?? 0.5} min={0} max={1} />
            </div>
            <RegionFields region={active?.region ?? defaultRegion} />
            <div className="audio-fields">
              <Value name="safe-margin" title="Safe margin" initial={active?.safe_margin ?? 0.1} min={0} max={0.25} />
              <label className="audio-field">Crop policy<select className={field} name="framing" defaultValue={active?.framing === "fit" ? "fit" : "manual"}>
                <option value="manual">Fill</option><option value="fit">Fit with padding</option>
              </select></label>
            </div>
            <label className="audio-field">Keyframes (seconds, x, y, zoom, rotation, easing)
              <textarea name="keyframes" className={field} rows={4} defaultValue={active?.keyframes.map((key) =>
                [seconds(key.offset_us), key.x, key.y, key.zoom, key.rotation, key.easing].join(", ")).join("\n")} />
            </label>
            <Button size="sm">Save camera effect</Button>
            {active && <Button type="button" variant="outline" size="sm"
              onClick={() => void operationRun((controller) => edit({ operation: "delete_effect", clip_id: clip.id }, controller))}>Remove camera effect</Button>}
          </form>
        </details>
      </>}
    </fieldset>
    <ExportPanel projectId={project.id} revision={state.revision} enabled={!!clip && !busy} mode={mode} preview label="Preview camera" startPreview={startCameraPreview} />
  </section>
}
