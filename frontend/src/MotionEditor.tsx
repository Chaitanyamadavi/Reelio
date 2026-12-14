import { useEffect, useState } from "react"
import ExportPanel from "@/ExportPanel"
import { Button } from "@/components/ui/button"
import {
  defaultProperties, defaultTransform, listMotionPresets, mutateMotion, readMotion,
  type MotionElement, type MotionReceipt, type MotionView, type Preset,
} from "@/lib/motion"
import { type Project, type TimelineState } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"

const field = "min-w-0 rounded border bg-background px-2 py-1.5 text-sm"
const componentNames: [MotionElement["kind"], string][] = [
  ["animated_text", "Animated text"], ["lower_third", "Lower third"], ["title_card", "Title card"],
  ["rectangle", "Rectangle"], ["circle", "Circle"], ["callout", "Callout box"], ["counter", "Counter"],
  ["progress_bar", "Progress bar"], ["bar_chart", "Bar chart"], ["image_overlay", "Image overlay"],
  ["browser_window", "Browser mockup"],
]
const animations = ["fade_in", "fade_out", "slide", "scale", "rotation", "bounce", "spring", "reveal", "pop_in", "mask_reveal"]
const easings = ["linear", "ease_in", "ease_out", "ease_in_out"]
const directions = ["left", "right", "up", "down"]
const label = (name: string) => name.replaceAll("_", " ")
const title = (item: MotionElement) => item.properties.text || componentNames.find(([kind]) => kind === item.kind)?.[1] || item.kind

function NumberField({ name, label: nameLabel, value, min, max, step = 1 }: {
  name: string; label: string; value: number; min: number; max: number; step?: number
}) {
  return <label className="grid gap-1 text-xs">{nameLabel}
    <input name={name} type="number" required min={min} max={max} step={step} defaultValue={value} className={field} />
  </label>
}

function ElementForm({ item, images, span, busy, save, remove }: {
  item?: MotionElement; images: Project["assets"]; span: number; busy: boolean
  save: (fields: FormData, kind: MotionElement["kind"]) => void; remove: () => void
}) {
  const transform = item?.transform ?? defaultTransform
  const props = item?.properties ?? defaultProperties
  const animation = item?.animations[0]
  const [kind, setKind] = useState<MotionElement["kind"]>(item?.kind ?? "animated_text")
  const requiresText = ["animated_text", "lower_third", "title_card", "callout", "browser_window"].includes(kind)
  return (
    <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); save(new FormData(event.currentTarget), kind) }}>
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="grid gap-1 text-xs">Component
          <select className={field} value={kind} onChange={(event) => setKind(event.target.value as MotionElement["kind"])}>
            {componentNames.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs">Start (s)<input className={field} name="start" required defaultValue={seconds(item?.start_us ?? 0)} /></label>
        <label className="grid gap-1 text-xs">End (s)<input className={field} name="end" required defaultValue={seconds(item?.end_us ?? (span || 1_000_000))} /></label>
        <label className="grid gap-1 text-xs">Motion text<input className={field} name="text" maxLength={280} required={requiresText} defaultValue={props.text} /></label>
        <label className="grid gap-1 text-xs">Subtitle<input className={field} name="subtitle" maxLength={280} defaultValue={props.subtitle} /></label>
        <NumberField name="layer" label="Layer" min={-100} max={100} value={item?.layer ?? 0} />
        {kind === "image_overlay" && <label className="grid gap-1 text-xs">Imported image
          <select name="image" className={field} required defaultValue={props.image_asset_id ?? ""}>
            <option value="">Select image</option>{images.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}
          </select>
        </label>}
        {kind === "counter" && <>
          <NumberField name="from" label="Counter start" min={-1_000_000} max={1_000_000} value={props.from_value} />
          <NumberField name="to" label="Counter end" min={-1_000_000} max={1_000_000} value={props.to_value} />
        </>}
        {kind === "progress_bar" && <NumberField name="progress" label="Progress target (%)" min={0} max={100} value={props.progress} />}
        {kind === "bar_chart" && <label className="grid gap-1 text-xs sm:col-span-2">Bars, one label:value per line
          <textarea className={field} name="bars" required defaultValue={props.bars.map((bar) => bar.label + ":" + bar.value).join("\n") || "First:30\nSecond:65"} />
        </label>}
      </div>
      <details className="rounded border p-2">
        <summary className="cursor-pointer text-xs font-medium">Layout and colour</summary>
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          <NumberField name="x" label="X (%)" min={-200} max={300} step={0.1} value={transform.x} />
          <NumberField name="y" label="Y (%)" min={-200} max={300} step={0.1} value={transform.y} />
          <NumberField name="width" label="Width (%)" min={1} max={200} step={0.1} value={transform.width} />
          <NumberField name="height" label="Height (%)" min={1} max={200} step={0.1} value={transform.height} />
          <NumberField name="anchor_x" label="Anchor X (%)" min={0} max={100} step={0.1} value={transform.anchor_x} />
          <NumberField name="anchor_y" label="Anchor Y (%)" min={0} max={100} step={0.1} value={transform.anchor_y} />
          <NumberField name="scale" label="Scale" min={0.01} max={10} step={0.01} value={transform.scale} />
          <NumberField name="rotation" label="Rotation (degrees)" min={-3600} max={3600} step={0.1} value={transform.rotation} />
          <NumberField name="opacity" label="Opacity (%)" min={0} max={100} step={0.1} value={transform.opacity * 100} />
          <NumberField name="font_size" label="Font size" min={8} max={180} value={props.font_size} />
          <label className="grid gap-1 text-xs">Font family<input className={field} name="font" required defaultValue={props.font_family} /></label>
          <label className="grid gap-1 text-xs">Font weight<select className={field} name="weight" defaultValue={props.font_weight}><option value="normal">Normal</option><option value="bold">Bold</option></select></label>
          <label className="grid gap-1 text-xs">Text colour<input className={field} type="color" name="colour" defaultValue={props.colour} /></label>
          <label className="grid gap-1 text-xs">Background<input className={field} type="color" name="background" defaultValue={props.background} /></label>
          <label className="grid gap-1 text-xs">Accent<input className={field} type="color" name="accent" defaultValue={props.accent} /></label>
        </div>
      </details>
      <details className="rounded border p-2">
        <summary className="cursor-pointer text-xs font-medium">First animation</summary>
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          <label className="grid gap-1 text-xs">Animation
            <select className={field} name="animation" defaultValue={animation?.kind ?? ""}>
              <option value="">None</option>{animations.map((value) => <option key={value} value={value}>{label(value)}</option>)}
            </select>
          </label>
          <label className="grid gap-1 text-xs">Duration (s)
            <input className={field} name="animation_duration" defaultValue={seconds(animation?.duration_us ?? 450_000)} />
          </label>
          <label className="grid gap-1 text-xs">Animation edge
            <select className={field} name="edge" defaultValue={animation?.edge ?? "start"}><option value="start">Start</option><option value="end">End</option></select>
          </label>
          <label className="grid gap-1 text-xs">Direction
            <select className={field} name="direction" defaultValue={animation?.direction ?? "left"}>{directions.map((value) => <option key={value}>{value}</option>)}</select>
          </label>
          <label className="grid gap-1 text-xs">Animation easing
            <select className={field} name="ease" defaultValue={animation?.easing ?? "ease_out"}>{easings.map((value) => <option key={value} value={value}>{label(value)}</option>)}</select>
          </label>
          <NumberField name="amount" label="Amount" min={0} max={360} step={0.1} value={animation?.amount ?? 20} />
        </div>
      </details>
      <div className="flex gap-2">
        <Button disabled={busy}>{item ? "Save motion" : "Add motion"}</Button>
        {item && <Button type="button" variant="secondary" disabled={busy} onClick={remove}>Delete motion</Button>}
      </div>
    </form>
  )
}

export default function MotionEditor({ project, timeline, span, revision, onEdited, initialSelection }: {
  project: Project; timeline?: TimelineState["timeline"]; span: number; revision?: number; onEdited: () => void; initialSelection?: string
}) {
  const id = project.id
  const [view, setView] = useState<MotionView | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [preset, setPreset] = useState("cinematic_title")
  const [selected, setSelected] = useState(initialSelection ?? "")
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const element = view?.elements.find((item) => item.id === selected)
  const images = project.assets.filter((asset) => asset.kind === "image")
  const clips = (timeline?.tracks ?? []).flatMap((track) => {
    const ordered = [...track.clips].sort((a, b) => a.timeline_start_us - b.timeline_start_us)
    return ordered.flatMap((left, index) => {
      const right = ordered[index + 1]
      return right && left.timeline_start_us + left.source_end_us - left.source_start_us === right.timeline_start_us
        ? [{ left, right }] : []
    })
  })
  const name = (asset: string) => project.assets.find((item) => item.id === asset)?.filename ?? "Clip"

  useEffect(() => {
    const controller = new AbortController()
    void listMotionPresets(controller.signal).then(setPresets, (error: Error) => {
      if (!controller.signal.aborted) setError(error.message)
    })
    return () => controller.abort()
  }, [])
  useEffect(() => {
    if (revision === undefined) return
    const controller = new AbortController()
    void readMotion(id, controller.signal).then(
      (fresh) => { if (!controller.signal.aborted) setView((current) => !current || fresh.revision >= current.revision ? fresh : current) },
      (error: Error) => { if (!controller.signal.aborted) setError(error.message) },
    )
    return () => controller.abort()
  }, [id, revision, refresh])

  async function run(action: (current: number) => Promise<MotionReceipt>) {
    if (!view || busy) return
    setBusy(true)
    setError("")
    try {
      const result = await action(view.revision)
      setView((current) => current && current.revision <= result.revision ? { ...current, revision: result.revision } : current)
      setRefresh((value) => value + 1)
      onEdited()
      return result
    } catch (error) {
      setError(error instanceof Error ? error.message : "Motion change failed.")
      setRefresh((value) => value + 1)
    } finally {
      setBusy(false)
    }
  }

  function save(fields: FormData, kind: MotionElement["kind"]) {
    void run((current) => {
      const value = (key: string) => String(fields.get(key) ?? "")
      const numeric = (key: string) => Number(value(key))
      const transform = {
        x: numeric("x"), y: numeric("y"), width: numeric("width"), height: numeric("height"),
        anchor_x: numeric("anchor_x"), anchor_y: numeric("anchor_y"), scale: numeric("scale"),
        rotation: numeric("rotation"), opacity: numeric("opacity") / 100,
      }
      const old = element?.properties ?? defaultProperties
      const bars = kind === "bar_chart" ? value("bars").split("\n").filter(Boolean).map((line) => {
        const [name, amount] = line.split(":")
        if (!amount?.trim() || !Number.isFinite(Number(amount))) throw new Error("Use label:value for each bar.")
        return { label: name.trim(), value: Number(amount) }
      }) : old.bars
      const properties = {
        ...old, text: value("text"), subtitle: value("subtitle"), colour: value("colour"), background: value("background"),
        accent: value("accent"), font_family: value("font"), font_size: numeric("font_size"), font_weight: value("weight"),
        image_asset_id: kind === "image_overlay" ? value("image") : null,
        from_value: kind === "counter" ? numeric("from") : old.from_value,
        to_value: kind === "counter" ? numeric("to") : old.to_value,
        progress: kind === "progress_bar" ? numeric("progress") : old.progress, bars,
      }
      const first = value("animation")
      const animations = first ? [{
        kind: first, duration_us: timestamp(fields, "animation_duration"), edge: value("edge"),
        direction: value("direction"), easing: value("ease"), amount: numeric("amount"),
        delay_us: element?.animations[0]?.delay_us ?? 0,
      }, ...element?.animations.slice(1) ?? []] : element?.animations.slice(1) ?? []
      const input = { kind, transform, properties, animations, layer: numeric("layer"),
        start_us: timestamp(fields, "start"), end_us: timestamp(fields, "end") }
      return element
        ? mutateMotion(id, "/" + element.id, { revision: current, changes: input }, "PATCH")
        : mutateMotion(id, "", { revision: current, element: input })
    }).then((result) => { if (result?.element_id) setSelected(result.element_id) })
  }

  const block = (start: number, end: number) => ({
    left: Math.min(100, 100 * start / Math.max(1, span)) + "%",
    width: Math.min(100, 100 * (end - start) / Math.max(1, span)) + "%",
  })
  if (!view) return <p className="text-sm text-muted-foreground">{error || "Loading motion…"}</p>

  return (
    <div className="space-y-4">
      <section aria-label="Motion track" className="space-y-3 rounded-lg border p-3">
        <h5 className="text-sm font-semibold">Motion track</h5>
        <div className="relative h-9 overflow-hidden rounded border bg-background">
          {view.elements.map((item) => <button key={item.id} type="button" aria-pressed={item.id === selected}
            className="absolute inset-y-1 min-w-1 truncate rounded bg-primary px-1 text-xs text-primary-foreground aria-pressed:ring-2 aria-pressed:ring-foreground"
            style={{ ...block(item.start_us, item.end_us), zIndex: item.layer + 100 }} onClick={() => setSelected(item.id)}>{title(item)}</button>)}
        </div>
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
          event.preventDefault()
          const values = new FormData(event.currentTarget)
          void run((current) => mutateMotion(id, "/presets", {
            revision: current, preset, start_us: timestamp(values, "start"), end_us: timestamp(values, "end"),
            text: String(values.get("title") ?? "").trim() || null,
            properties: preset === "logo_reveal" ? { image_asset_id: values.get("image") } : null,
          })).then((result) => { if (result?.element_id) setSelected(result.element_id) })
        }}>
          <label className="grid gap-1 text-xs">Motion preset<select aria-label="Motion preset" className={field} value={preset} onChange={(event) => setPreset(event.target.value)}>
            {presets.map((option) => <option key={option.name} value={option.name}>{option.label}</option>)}
          </select></label>
          <label className="grid gap-1 text-xs">Preset start (s)<input name="start" required className={field} defaultValue="0" /></label>
          <label className="grid gap-1 text-xs">Preset end (s)<input name="end" required className={field} defaultValue={seconds(span || 1_000_000)} /></label>
          {preset === "logo_reveal" ? <label className="grid gap-1 text-xs">Logo<select className={field} name="image" required defaultValue="">
            <option value="">Select image</option>{images.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}
          </select></label> : <label className="grid gap-1 text-xs">Preset text<input className={field} name="title" placeholder="Use default text" /></label>}
          <Button disabled={busy || !presets.length}>Apply motion preset</Button>
        </form>
        <label className="grid gap-1 text-xs">Motion element
          <select className={field} value={element?.id ?? ""} onChange={(event) => setSelected(event.target.value)}>
            <option value="">New motion element</option>
            {view.elements.map((item) => <option key={item.id} value={item.id}>{title(item)}</option>)}
          </select>
        </label>
        <ElementForm key={(element?.id ?? "new") + ":" + view.revision} item={element} span={span} images={images}
          busy={busy} save={save} remove={() => { if (element) void run((current) => mutateMotion(id, "/" + element.id + "/delete", { revision: current })) }} />
        {element && <details className="rounded border p-2">
          <summary className="cursor-pointer text-xs font-medium">Keyframes</summary>
          {element.keyframes.map((key) => <div key={key.property + ":" + key.offset_us} className="flex flex-wrap items-center justify-between gap-2 py-1 text-xs">
            <span>{key.property} · {seconds(key.offset_us)} s · {key.value} · {label(key.easing)}</span>
            <Button type="button" variant="secondary" disabled={busy} onClick={() => void run((current) =>
              mutateMotion(id, "/" + element.id + "/keyframes", { revision: current, keyframes: element.keyframes.filter((item) => item !== key) }, "PUT")
            )}>Remove</Button>
          </div>)}
          <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(event) => {
            event.preventDefault()
            const values = new FormData(event.currentTarget)
            void run((current) => {
              const property = values.get("property")
              const offset = timestamp(values, "offset")
              const keyframes = element.keyframes.filter((key) => key.property !== property || key.offset_us !== offset)
              return mutateMotion(id, "/" + element.id + "/keyframes", { revision: current,
                keyframes: [...keyframes, { property, offset_us: offset, value: Number(values.get("value")), easing: values.get("easing") }],
              }, "PUT")
            })
          }}>
            <label className="grid gap-1 text-xs">Property<select name="property" className={field}>{["x", "y", "scale", "rotation", "opacity"].map((key) => <option key={key}>{key}</option>)}</select></label>
            <label className="grid gap-1 text-xs">Offset (s)<input name="offset" required className={field} defaultValue="0" /></label>
            <label className="grid gap-1 text-xs">Value<input name="value" type="number" step="any" required className={field} /></label>
            <label className="grid gap-1 text-xs">Easing<select name="easing" className={field}>{easings.map((value) => <option key={value} value={value}>{label(value)}</option>)}</select></label>
            <Button variant="secondary" disabled={busy}>Save keyframe</Button>
          </form>
        </details>}
      </section>
      <section aria-label="Transitions" className="space-y-3 rounded-lg border p-3">
        <h5 className="text-sm font-semibold">Transitions</h5>
        {view.transitions.map((item) => <div key={item.id} className="flex items-center justify-between text-xs">
          <span>{label(item.kind)} · {seconds(view.windows[item.id][1])} s</span>
          <Button type="button" variant="secondary" disabled={busy} onClick={() => void run((current) =>
            mutateMotion(id, "/transitions/" + item.id + "/delete", { revision: current })
          )}>Remove transition</Button>
        </div>)}
        {clips.length ? <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
          event.preventDefault()
          const values = new FormData(event.currentTarget)
          const [from, to] = String(values.get("cut")).split(":")
          void run((current) => mutateMotion(id, "/transitions", { revision: current, transition: {
            from_clip_id: from, to_clip_id: to, kind: values.get("kind"), duration_us: timestamp(values, "duration"),
            direction: values.get("direction"), colour: values.get("colour"),
          } }))
        }}>
          <label className="grid gap-1 text-xs">Cut<select name="cut" className={field}>
            {clips.map(({ left, right }) => <option key={right.id} value={left.id + ":" + right.id}>
              {name(left.asset_id)} → {name(right.asset_id)} at {seconds(right.timeline_start_us)} s
            </option>)}
          </select></label>
          <label className="grid gap-1 text-xs">Effect<select name="kind" className={field}>{["crossfade", "slide", "wipe", "fade_through_colour", "scale", "iris"].map((type) => <option key={type} value={type}>{label(type)}</option>)}</select></label>
          <label className="grid gap-1 text-xs">Duration (s)<input name="duration" required className={field} defaultValue="0.5" /></label>
          <label className="grid gap-1 text-xs">Direction<select name="direction" className={field}>{directions.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label className="grid gap-1 text-xs">Fade colour<input name="colour" className={field} type="color" defaultValue="#000000" /></label>
          <Button disabled={busy}>Add transition</Button>
        </form> : <p className="text-xs text-muted-foreground">Place two touching clips on the same track to add a transition.</p>}
      </section>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <ExportPanel projectId={id} revision={view.revision} enabled={span > 0 && !busy} preview />
    </div>
  )
}
