import { useEffect, useRef, useState, type FormEvent } from "react"
import ExportPanel from "@/ExportPanel"
import { Button } from "@/components/ui/button"
import type { Project, RenderMode, TimelineState } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"
import { analyzeVisual, cancelSegmentation, colorPresets, controls, editVisual, effects, importLut,
  maskPreviewUrl, nameOf, personModel, segmentationStatus, startSegmentation, startVisualBaseline,
  startVisualPreview, visualPresets, type Depth, type Mask, type PersonModel, type SegmentationJob,
  type VisualAnalysis, type VisualPreset } from "@/lib/visual"

const field = "min-w-0 rounded-md border bg-background px-2 py-1.5 text-sm"

function Numeric({ name, title, value, min, max }: {
  name: string; title: string; value: number; min: number; max?: number
}) {
  return <label className="audio-field">{title}<input className={field} type="number" name={name}
    defaultValue={value} min={min} max={max} step="any" required /></label>
}

const isActive = (job?: SegmentationJob) => job?.status === "queued" || job?.status === "running"

function maskFrom(form: FormData, clipId: string, current?: Mask): Mask {
  const read = (name: string) => Number(form.get(name))
  return {
    ...current, clip_id: clipId, kind: form.get("mask-kind") as Mask["kind"],
    region: { x: read("left"), y: read("top"), width: read("width"), height: read("height") },
    invert: form.has("invert"), feather: read("feather"), expansion: read("expansion"),
    segmentation: { interval_us: timestamp(form, "interval"), smoothing: read("smoothing"),
      confidence: read("confidence"), fallback: form.get("fallback") as Mask["segmentation"]["fallback"] },
  }
}

function effectKeyframes(source: string) {
  return source.split("\n").filter((line) => line.trim()).map((line) => {
    const [time, strength, extra] = line.split(",").map((part) => part.trim())
    if (!time || !strength || extra !== undefined || !Number.isFinite(Number(strength))) {
      throw new Error("Enter an offset in seconds and an intensity on each line.")
    }
    const fields = new FormData()
    fields.set("offset", time)
    return { offset_us: timestamp(fields, "offset"), intensity: Number(strength) }
  })
}

export default function VisualEditor({ project, state, selectedId, effectId, mode, onEdited }: {
  project: Project; state: TimelineState; selectedId?: string; effectId?: string
  mode: RenderMode; onEdited: (next: TimelineState) => void
}) {
  const [clipId, setClipId] = useState(selectedId ?? "")
  const [selection, setSelection] = useState(effectId ?? "")
  const [global, setGlobal] = useState(false)
  const [colors, setColors] = useState<VisualPreset[]>([])
  const [looks, setLooks] = useState<VisualPreset[]>([])
  const [model, setModel] = useState<PersonModel>()
  const [style, setStyle] = useState("cinematic")
  const [intensity, setIntensity] = useState(.65)
  const [compare, setCompare] = useState(false)
  const [analysis, setAnalysis] = useState<VisualAnalysis>()
  const [job, setJob] = useState<SegmentationJob>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [background, setBackground] = useState<"color" | "image">("color")
  const operation = useRef<AbortController | null>(null)
  const clips = (state.timeline.tracks[0]?.clips ?? []).filter((clip) =>
    project.assets.some((asset) => asset.id === clip.asset_id && asset.kind === "video"))
  const clip = clips.find((item) => item.id === clipId) ?? clips[0]
  const visual = state.timeline.visual
  const grade = visual?.grades.find((item) => (item.clip_id ?? null) === (global ? null : clip?.id))
  const activeMask = visual?.masks.find((item) => item.clip_id === clip?.id)
  const applicable = visual?.effects.filter((item) => item.clip_id === clip?.id) ?? []
  const effect = applicable.find((item) => item.id === selection)
  const swatch = colors.find((item) => item.id === style)?.controls
  const layers = [
    ...(state.timeline.text ?? []).map((item) => ({ value: "text:" + item.id, label: item.text })),
    ...(state.timeline.motion ?? []).map((item) => ({ value: "motion:" + item.id, label: item.properties.text || item.kind })),
  ]

  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([colorPresets(controller.signal), visualPresets(controller.signal), personModel(controller.signal)])
      .then(([colorList, lookList, details]) => { setColors(colorList); setLooks(lookList); setModel(details) })
      .catch((problem: Error) => { if (!controller.signal.aborted) setError(problem.message) })
    return () => { controller.abort(); operation.current?.abort() }
  }, [])

  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setBusy(true)
    setError("")
    try { await action(controller.signal) }
    catch (problem) { if (!controller.signal.aborted) setError(problem instanceof Error ? problem.message : "The visual operation failed.") }
    finally { operation.current = null; if (!controller.signal.aborted) setBusy(false) }
  }

  async function save(action: object, signal: AbortSignal, revision = state.revision) {
    const next = await editVisual(project.id, revision, action, signal)
    onEdited(next)
    return next
  }

  function submit(event: FormEvent<HTMLFormElement>, handler: (form: FormData, signal: AbortSignal) => Promise<unknown>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void run(async (signal) => { await handler(form, signal) })
  }

  function presetElement(value: FormDataEntryValue | null): Depth | undefined {
    const [kind, id] = String(value ?? "").split(":")
    return id && (kind === "text" || kind === "motion") ? { kind, element_id: id } : undefined
  }

  const key = (clip?.id ?? "") + ":" + state.revision
  return <section aria-label="Visual Inspector" className="audio-form">
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <fieldset className="audio-form" disabled={busy}>
      <label className="audio-field">Picture clip<select className={field} value={clip?.id ?? ""} onChange={(event) => {
        setClipId(event.target.value); setSelection(""); setJob(undefined); setAnalysis(undefined)
      }}>
        {!clip && <option value="">Add video to the timeline</option>}
        {clips.map((item) => <option key={item.id} value={item.id}>
          {project.assets.find((asset) => asset.id === item.asset_id)?.filename} · {seconds(item.timeline_start_us)} s
        </option>)}
      </select></label>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={global} onChange={(event) => setGlobal(event.target.checked)} /> Grade entire project</label>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={!clip} onClick={() => clip && void run((signal) =>
          save({ operation: "auto_correct", clip_id: clip.id, mode }, signal).then(() => {}))}>Auto colour correct</Button>
        <Button size="sm" variant="outline" disabled={!clip} onClick={() => clip && void run(async (signal) =>
          setAnalysis(await analyzeVisual(project.id, clip.id, mode, signal)))}>Analyze source</Button>
      </div>
      {analysis && <p className="text-xs text-muted-foreground">{analysis.samples} samples · Midtone {Math.round(analysis.exposure * 100)}% ·
        Contrast {Math.round(analysis.contrast * 100)}% · Clipped shadows {Math.round(analysis.shadow_clipping * 100)}% ·
        Clipped highlights {Math.round(analysis.highlight_clipping * 100)}%</p>}
      <form className="audio-form" onSubmit={(event) => submit(event, (_, signal) => save({
        operation: "grade", clip_id: global ? null : clip?.id, preset: style, intensity,
      }, signal))}>
        <label className="audio-field">Colour preset<select className={field} value={style}
          onChange={(event) => setStyle(event.target.value)}>
          {colors.map((preset) => <option key={preset.id} value={preset.id}>{nameOf(preset.id)}</option>)}
        </select></label>
        <label className="audio-field">Preset intensity <output>{Math.round(intensity * 100)}%</output>
          <input type="range" min={0} max={1} step={.01} value={intensity} onChange={(event) => setIntensity(Number(event.target.value))} />
        </label>
        {swatch && <div className="grid grid-cols-2 gap-2 text-xs text-muted-foreground" aria-label="Approximate colour preset swatches">
          <div><div className="h-5 rounded-sm bg-[linear-gradient(110deg,#22202e,#ab6b61,#7fa59b,#dac8a1)]" />Before</div>
          <div><div className="h-5 rounded-sm bg-[linear-gradient(110deg,#22202e,#ab6b61,#7fa59b,#dac8a1)]" style={{ filter:
            `brightness(${1 + (swatch.brightness ?? 0) * intensity}) contrast(${1 + (swatch.contrast ?? 0) * intensity}) saturate(${1 + (swatch.saturation ?? 0) * intensity}) sepia(${Math.max(0, swatch.temperature ?? 0) * intensity})`
          }} />Preset</div>
        </div>}
        <Button size="sm" variant="secondary" disabled={!colors.length || (!clip && !global)}>Apply colour preset</Button>
      </form>
      <details>
        <summary>Manual colour controls</summary>
        <form className="audio-form" key={key + global} onSubmit={(event) => submit(event, (form, signal) => save({
          operation: "grade", clip_id: global ? null : clip?.id,
          controls: Object.fromEntries(controls.map((name) => [name, Number(form.get(name))])),
        }, signal))}>
          <div className="audio-fields">{controls.map((name) => <Numeric key={name} name={name}
            title={name === "red" || name === "green" || name === "blue" ? nameOf(name) + " balance" : nameOf(name)}
            value={grade?.controls[name] ?? 0} min={name === "exposure" ? -2 : name === "sharpening" ? 0 : -1}
            max={name === "exposure" ? 2 : 1} />)}</div>
          <div className="flex flex-wrap gap-2"><Button size="sm" disabled={!clip && !global}>Save correction</Button>
            <Button size="sm" type="button" variant="outline" onClick={() => void run(async (signal) => {
              await save({ operation: "grade", clip_id: global ? null : clip?.id }, signal)
            })}>Reset correction</Button></div>
        </form>
      </details>
      <details>
        <summary>Imported LUT</summary>
        <form className="audio-form" key={key + global} onSubmit={(event) => submit(event, async (form, signal) => {
          const file = form.get("lut")
          const digest = file instanceof File && file.size ? (await importLut(project.id, file, signal)).digest : grade?.lut
          if (!digest) throw new Error("Choose a .cube LUT file.")
          await save({ operation: "lut", clip_id: global ? null : clip?.id, digest, intensity: Number(form.get("lut-intensity")) }, signal)
        })}>
          <label className="audio-field">3D LUT<input className={field} type="file" name="lut" accept=".cube" /></label>
          <Numeric title="LUT intensity" name="lut-intensity" value={grade?.lut_intensity ?? 1} min={0} max={1} />
          <div className="flex flex-wrap gap-2"><Button size="sm" disabled={!clip && !global}>Apply LUT</Button>
            {grade?.lut && <Button type="button" size="sm" variant="outline" onClick={() => void run(async (signal) => {
              await save({ operation: "lut", clip_id: global ? null : clip?.id, digest: null }, signal)
            })}>Remove LUT</Button>}</div>
        </form>
      </details>
      {clip && <>
        <details>
          <summary>Visual recipes and effects</summary>
          <form className="audio-form" onSubmit={(event) => submit(event, (form, signal) => save({
            operation: "preset", clip_id: clip.id, preset: form.get("recipe"), intensity,
            element: presetElement(form.get("recipe-layer")),
          }, signal))}>
            <label className="audio-field">Visual recipe<select className={field} name="recipe">
              {looks.map((preset) => <option key={preset.id} value={preset.id}>{nameOf(preset.id)}</option>)}
            </select></label>
            <label className="audio-field">Graphic for depth recipe<select className={field} name="recipe-layer" defaultValue="">
              <option value="">Choose text or motion</option>
              {layers.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select></label>
            <Button size="sm" variant="secondary" disabled={!looks.length}>Apply visual recipe</Button>
          </form>
          <label className="audio-field">Edit effect<select className={field} value={effect?.id ?? ""}
            onChange={(event) => setSelection(event.target.value)}>
            <option value="">Add effect</option>
            {applicable.map((item) => <option key={item.id} value={item.id}>{nameOf(item.kind)} · {seconds(item.start_us)} s</option>)}
          </select></label>
          <form className="audio-form" key={key + selection} onSubmit={(event) => submit(event, (form, signal) => save({
            operation: effect ? "edit_effect" : "add_effect",
            effect: { id: effect?.id, clip_id: clip.id, kind: form.get("effect"),
              start_us: timestamp(form, "start"), end_us: timestamp(form, "end"),
              intensity: Number(form.get("strength")), color: form.get("tint"), layer: Number(form.get("order")),
              keyframes: effectKeyframes(String(form.get("keyframes"))) },
          }, signal))}>
            <label className="audio-field">Effect<select className={field} name="effect" defaultValue={effect?.kind ?? "vignette"}>
              {effects.map((item) => <option key={item} value={item}>{nameOf(item)}</option>)}
            </select></label>
            <div className="audio-fields">
              <Numeric name="start" title="Source start (s)" value={(effect?.start_us ?? clip.source_start_us) / 1e6} min={0} />
              <Numeric name="end" title="Source end (s)" value={(effect?.end_us ?? clip.source_end_us) / 1e6} min={0.001} />
              <Numeric name="strength" title="Effect intensity" value={effect?.intensity ?? .35} min={0} max={1} />
              <Numeric name="order" title="Layer order" value={effect?.layer ?? 0} min={0} max={32} />
              <label className="audio-field">Tint colour<input type="color" name="tint" defaultValue={effect?.color ?? "#f2b078"} /></label>
            </div>
            <label className="audio-field">Keyframes (offset seconds, intensity)<textarea className={field} name="keyframes" rows={3}
              defaultValue={effect?.keyframes.map((item) => `${seconds(item.offset_us)}, ${item.intensity}`).join("\n")} /></label>
            <div className="flex flex-wrap gap-2"><Button size="sm">{effect ? "Save effect" : "Add effect"}</Button>
              {effect && <Button type="button" size="sm" variant="outline" onClick={() => void run(async (signal) => {
                await save({ operation: "delete_effect", effect_id: effect.id }, signal); setSelection("")
              })}>Delete effect</Button>}</div>
          </form>
        </details>
        <details>
          <summary>Subject mask and background</summary>
          {model && <p className="text-xs text-muted-foreground">
            Person model {model.available ? "ready" : "requires local setup"} · {Math.round(model.bytes / 1024)} KiB ·
            {model.width} × {model.height} inference · {model.inference_threads} CPU thread · up to {model.max_samples} samples
          </p>}
          <form className="audio-form" key={key} onSubmit={(event) => submit(event, (form, signal) =>
            save({ operation: "mask", mask: maskFrom(form, clip.id, activeMask) }, signal))}>
            <label className="audio-field">Mask shape<select className={field} name="mask-kind" defaultValue={activeMask?.kind ?? "ellipse"}>
              <option value="ellipse">Ellipse</option><option value="rectangle">Rectangle</option>
              <option value="person" disabled={!model?.available}>Person foreground</option>
            </select></label>
            <div className="audio-fields">
              <Numeric title="Left" name="left" value={activeMask?.region.x ?? .25} min={0} max={1} />
              <Numeric title="Top" name="top" value={activeMask?.region.y ?? .1} min={0} max={1} />
              <Numeric title="Width" name="width" value={activeMask?.region.width ?? .5} min={.05} max={1} />
              <Numeric title="Height" name="height" value={activeMask?.region.height ?? .8} min={.05} max={1} />
              <Numeric title="Feather" name="feather" value={activeMask?.feather ?? .025} min={0} max={.12} />
              <Numeric title="Expand or contract" name="expansion" value={activeMask?.expansion ?? 0} min={-.1} max={.1} />
              <Numeric title="Sampling interval (s)" name="interval" value={(activeMask?.segmentation.interval_us ?? 200_000) / 1e6} min={.1} max={2} />
              <Numeric title="Person confidence" name="confidence" value={activeMask?.segmentation.confidence ?? .55} min={.3} max={.85} />
              <Numeric title="Smoothing" name="smoothing" value={activeMask?.segmentation.smoothing ?? .45} min={0} max={1} />
              <label className="audio-field">Low confidence<select className={field} name="fallback" defaultValue={activeMask?.segmentation.fallback ?? "original"}>
                <option value="original">Keep original picture</option><option value="error">Stop and report</option>
              </select></label>
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="invert" defaultChecked={activeMask?.invert} /> Invert selection</label>
            <div className="flex flex-wrap gap-2"><Button size="sm">Save mask</Button>
              <Button type="button" variant="outline" size="sm" onClick={(event) => {
                const form = new FormData(event.currentTarget.form!)
                void run(async (signal) => {
                  let current = await startSegmentation(project.id, state.revision, mode, maskFrom(form, clip.id, activeMask), signal)
                  setJob(current)
                  while (isActive(current) && !signal.aborted) {
                    await new Promise((resolve) => window.setTimeout(resolve, 400))
                    if (signal.aborted) return
                    current = await segmentationStatus(project.id, current.id, signal)
                    setJob(current)
                  }
                  if (current.error) throw new Error(current.error)
                })
              }}>Preview mask</Button></div>
          </form>
          <form className="audio-form" onSubmit={(event) => submit(event, (form, signal) => save({
            operation: "background", clip_id: clip.id, color: background === "color" ? form.get("color") : null,
            image_id: background === "image" ? form.get("image") : null,
          }, signal))}>
            <label className="audio-field">Replacement type<select className={field} value={background}
              onChange={(event) => setBackground(event.target.value as typeof background)}>
              <option value="color">Solid colour</option><option value="image">Imported image</option>
            </select></label>
            {background === "color" ? <label className="audio-field">Background colour<input type="color" name="color"
              defaultValue={activeMask?.background_color ?? "#19233b"} /></label> :
              <label className="audio-field">Background image<select className={field} name="image" required defaultValue={activeMask?.background_asset_id ?? ""}>
                <option value="">Choose a still</option>
                {project.assets.filter((item) => item.kind === "image").map((item) =>
                  <option key={item.id} value={item.id}>{item.filename}</option>)}
              </select></label>}
            <div className="flex flex-wrap gap-2"><Button size="sm" disabled={!activeMask}>Replace background</Button>
              {(activeMask?.background_asset_id || activeMask?.background_color) && <Button type="button" size="sm" variant="outline"
                onClick={() => void run(async (signal) => { await save({ operation: "background", clip_id: clip.id }, signal) })}>Restore background</Button>}</div>
          </form>
        </details>
        {layers.length > 0 && <details>
          <summary>Graphic depth</summary>
          <form className="audio-form" onSubmit={(event) => submit(event, (form, signal) => save({
            operation: "depth", element: presetElement(form.get("graphic")), behind: form.get("depth") === "behind",
          }, signal))}>
            <label className="audio-field">Graphics element<select className={field} name="graphic">
              {layers.map((item) => {
                const layer = presetElement(item.value)
                const behind = visual?.behind.some((entry) => entry.kind === layer?.kind && entry.element_id === layer?.element_id)
                return <option key={item.value} value={item.value}>{item.label}{behind ? " · Behind subject" : ""}</option>
              })}
            </select></label>
            <label className="audio-field">Depth<select className={field} name="depth"><option value="behind">Behind subject</option>
              <option value="front">In front</option></select></label>
            <Button size="sm">Set graphic depth</Button>
          </form>
        </details>}
      </>}
    </fieldset>
    {job && <div role="status" className="audio-form">
      <span>{nameOf(job.status)} · {job.progress}% {job.cached && "· Cached mask"}</span>
      {isActive(job) && <Button size="sm" variant="outline" onClick={() =>
        void cancelSegmentation(project.id, job.id).catch((problem: Error) => setError(problem.message))}>Cancel segmentation</Button>}
      {job.status === "succeeded" && <>
        <img src={maskPreviewUrl(project.id, job.id)} alt="Sample subject mask, white foreground on black" className="max-h-36 rounded-md" />
        <span>{job.samples} samples · {job.low_confidence_samples} low-confidence samples</span>
      </>}
    </div>}
    <ExportPanel projectId={project.id} revision={state.revision} enabled={!!clip && !busy} mode={mode}
      preview label="Visual preview" startPreview={startVisualPreview} />
    <Button size="sm" variant="ghost" onClick={() => setCompare(!compare)} aria-expanded={compare}>Compare before and after</Button>
    {compare && <ExportPanel projectId={project.id} revision={state.revision} enabled={!!clip && !busy} mode={mode}
      preview label="Render before grade and effects" startPreview={startVisualBaseline} />}
  </section>
}
