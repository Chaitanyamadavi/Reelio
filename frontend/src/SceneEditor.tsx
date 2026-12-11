import { useEffect, useState, type FormEvent, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import ExportPanel from "@/ExportPanel"
import WebsiteCapture from "@/WebsiteCapture"
import { outputSize } from "@/lib/camera"
import type { Project, RenderMode, TimelineState } from "@/lib/projects"
import { brandDefaults, labelOf, previewScene, scenePost, type BoardShot, type Brand, type Layer, type Storyboard } from "@/lib/scene"
import { seconds, timestamp } from "@/lib/time"

const field = "w-full min-w-0 rounded-md border bg-background p-2 text-sm"
const kinds = ["text", "shape", "gradient", "image", "video", "browser", "device", "motion", "audio"] as const
const devices = ["browser", "laptop", "phone", "tablet", "window"] as const
const aspects = ["16:9", "9:16", "1:1", "4:5"] as const
const colours = ["primary", "secondary", "accent", "background", "text"] as const
const emptyShot: BoardShot = { template: "hero-introduction", options: { title: "", duration_us: 4_000_000 } }

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid gap-1">{label}{children}</label>
}

function Assets({ project, name = "asset", value, audio = false }: {project: Project; name?: string; value?: string | null; audio?: boolean }) {
  return <select className={field} name={name} defaultValue={value ?? ""}>
    <option value="">Choose an asset</option>
    {project.assets.filter((asset) => audio ? asset.kind === "audio" : asset.kind !== "audio").map((asset) =>
      <option value={asset.id} key={asset.id}>{asset.filename}</option>)}
    {value && !project.assets.some((asset) => asset.id === value) && <option value={value}>Recent capture</option>}
  </select>
}

function BrandForm({ project, brand, save }: { project: Project; brand: Brand; save: (brand: Brand) => void }) {
  return <form className="grid gap-2" onSubmit={(event) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const palette = Object.fromEntries(colours.map((key) => [key, String(data.get(key))]))
    save({ ...brand, ...palette, font_family: String(data.get("font")), logo_asset_id: String(data.get("logo") || "") || null,
      radius: Number(data.get("radius")), shadow: data.get("shadow") as Brand["shadow"] })
  }}>
    <div className="flex flex-wrap gap-2">{colours.map((key) => <Field key={key} label={labelOf(key)}><input name={key} type="color" defaultValue={brand[key]} /></Field>)}</div>
    <Field label="Installed font"><input name="font" className={field} maxLength={80} defaultValue={brand.font_family} required /></Field>
    <Field label="Brand logo"><select name="logo" className={field} defaultValue={brand.logo_asset_id ?? ""}>
      <option value="">No logo</option>{project.assets.filter((asset) => asset.kind === "image").map((asset) => <option value={asset.id} key={asset.id}>{asset.filename}</option>)}
    </select></Field>
    <div className="grid grid-cols-2 gap-2">
      <Field label="Corner radius"><input name="radius" className={field} type="number" min={0} max={200} defaultValue={brand.radius} required /></Field>
      <Field label="Shadow"><select name="shadow" className={field} defaultValue={brand.shadow}>
        <option value="none">None</option><option value="soft">Soft</option><option value="strong">Strong</option>
      </select></Field>
    </div>
    <Button size="sm" variant="secondary">Save brand</Button>
  </form>
}

function StoryboardForm({ board, project, templates, save, build }: {
  board?: Storyboard; project: Project; templates: string[]
  save: (board: Storyboard) => void; build: (board: Storyboard, replace: boolean) => void
}) {
  const [shots, setShots] = useState(() => (board?.scenes ?? [emptyShot]).map((shot, index) => ({ shot, key: index })))
  const [serial, setSerial] = useState(shots.length)
  const [error, setError] = useState("")
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const draft: Storyboard = {
      objective: String(data.get("objective")), target_duration_us: timestamp(data, "target"),
      aspect_ratio: data.get("aspect") as Storyboard["aspect_ratio"],
      scenes: shots.map(({ shot, key }) => {
        const duration_us = timestamp(data, `duration-${key}`)
        const transition = String(data.get(`transition-${key}`))
        return {
          ...shot, template: String(data.get(`template-${key}`)), description: String(data.get(`description-${key}`)),
          narration: String(data.get(`narration-${key}`)), audio_cue: String(data.get(`cue-${key}`)),
          audio_asset_id: String(data.get(`audio-${key}`) || "") || null,
          required_assets: String(data.get(`required-${key}`) || "").split(",").map((item) => item.trim()).filter(Boolean),
          transition: transition ? { kind: transition as NonNullable<BoardShot["transition"]>["kind"],
            duration_us: Math.min(duration_us, shot.transition?.duration_us ?? 350_000) } : null,
          options: { ...shot.options, title: String(data.get(`title-${key}`)), subtitle: String(data.get(`subtitle-${key}`)),
            assets: [`asset-${key}`, `second-${key}`].flatMap((name) => data.get(name) ? [String(data.get(name))] : []),
            intensity: Number(data.get(`intensity-${key}`)), duration_us },
        }
      }),
    }
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value")
    if (action === "build") build(draft, data.has("replace"))
    else save(draft)
  }
  return <form className="grid gap-2" onSubmit={(event) => {
    try { submit(event); setError("") }
    catch (error) { setError(error instanceof Error ? error.message : "Check the storyboard settings.") }
  }}>
    <Field label="Video objective"><textarea name="objective" className={field} defaultValue={board?.objective} maxLength={2000} rows={2} /></Field>
    <div className="grid grid-cols-2 gap-2">
      <Field label="Target time (s)"><input name="target" className={field} defaultValue={seconds(board?.target_duration_us ?? 4_000_000)} inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,6})?" required /></Field>
      <Field label="Aspect ratio"><select name="aspect" className={field} defaultValue={board?.aspect_ratio ?? "16:9"}>
        {aspects.map((item) => <option key={item}>{item}</option>)}
      </select></Field>
    </div>
    {shots.map(({ shot, key }, index) => <details key={key} className="scene-card" open={shots.length === 1}>
      <summary>Scene {index + 1} · {shot.options.title || labelOf(shot.template)}</summary>
      <Field label="Template"><select name={`template-${key}`} className={field} defaultValue={shot.template}>{templates.map((item) => <option value={item} key={item}>{labelOf(item)}</option>)}</select></Field>
      <Field label="On-screen title"><input name={`title-${key}`} className={field} defaultValue={shot.options.title} maxLength={2000} /></Field>
      <Field label="On-screen subtitle"><input name={`subtitle-${key}`} className={field} defaultValue={shot.options.subtitle} maxLength={2000} /></Field>
      <Field label="Scene description"><textarea name={`description-${key}`} className={field} defaultValue={shot.description} maxLength={2000} rows={2} /></Field>
      <Field label="Narration"><textarea name={`narration-${key}`} className={field} defaultValue={shot.narration} maxLength={2000} rows={2} /></Field>
      <Field label="Required assets (comma-separated)"><input name={`required-${key}`} className={field} defaultValue={shot.required_assets?.join(", ")} /></Field>
      <Field label="Screen asset"><Assets project={project} name={`asset-${key}`} value={shot.options.assets?.[0]} /></Field>
      <Field label="Second screen"><Assets project={project} name={`second-${key}`} value={shot.options.assets?.[1]} /></Field>
      <Field label="Imported narration"><Assets project={project} name={`audio-${key}`} value={shot.audio_asset_id} audio /></Field>
      <Field label="Audio cue"><input name={`cue-${key}`} className={field} defaultValue={shot.audio_cue} maxLength={2000} /></Field>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Scene time (s)"><input name={`duration-${key}`} className={field} defaultValue={seconds(shot.options.duration_us)} inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,6})?" required /></Field>
        <Field label="Transition"><select name={`transition-${key}`} className={field} defaultValue={shot.transition?.kind ?? ""}>
          <option value="">Cut</option><option value="crossfade">Crossfade</option><option value="fade">Fade in</option><option value="slide">Slide</option><option value="wipe">Wipe</option>
        </select></Field>
      </div>
      <Field label="Animation intensity"><input name={`intensity-${key}`} type="range" min={0} max={1} step={0.05} defaultValue={shot.options.intensity ?? 0.65} /></Field>
      <div className="scene-buttons">
        <Button size="sm" variant="outline" type="button" disabled={!index} onClick={() => setShots(shots.toSpliced(index - 1, 2, shots[index], shots[index - 1]))}>Move earlier</Button>
        <Button size="sm" variant="outline" type="button" disabled={shots.length < 2} onClick={() => setShots(shots.filter((entry) => key !== entry.key))}>Remove shot</Button>
      </div>
    </details>)}
    <Button size="sm" type="button" variant="outline" disabled={shots.length >= 30} onClick={() => { setShots([...shots, { shot: emptyShot, key: serial }]); setSerial(serial + 1) }}>Add storyboard shot</Button>
    <label><input type="checkbox" name="replace" /> Replace existing scenes when building</label>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="scene-buttons"><Button size="sm" variant="secondary">Save storyboard</Button><Button size="sm" value="build">Build scenes</Button></div>
  </form>
}

function LayerForm({ project, layer, save }: {project: Project; layer?: Layer; save: (layer: object) => void}) {
  const [kind, setKind] = useState<Layer["kind"]>(layer?.kind ?? "text")
  const [error, setError] = useState("")
  const visualMedia = ["image", "video", "browser", "device"].includes(kind)
  return <form className="grid gap-2" onSubmit={(event) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const raw = String(data.get("advanced") ?? "").trim()
    let advanced
    try {
      advanced = raw ? JSON.parse(raw) : {}
      if (typeof advanced !== "object" || !advanced || Array.isArray(advanced)) throw new Error()
    } catch {
      setError("Enter a JSON object for advanced layer settings.")
      return
    }
    setError("")
    const duration = 3_000_000
    const motion = kind === "motion" ? layer?.motion ?? {
      kind: "progress_bar", start_us: 0, end_us: duration, properties: { text: String(data.get("copy") ?? "") },
    } : null
    save({
      ...layer, kind, id: layer?.id ?? crypto.randomUUID(), name: String(data.get("name")),
      text: String(data.get("copy") ?? layer?.text ?? ""), asset_id: data.get("asset") || null,
      colour: data.get("colour") || layer?.colour || null, device: data.get("device") || layer?.device || "browser",
      perspective: Number(data.get("perspective") ?? layer?.perspective ?? 0), motion,
      transform: { ...layer?.transform, x: Number(data.get("x")), y: Number(data.get("y")), width: Number(data.get("width")),
        height: Number(data.get("height")), opacity: Number(data.get("opacity")), rotation: Number(data.get("rotation")) },
      ...advanced,
    })
  }}>
    <div className="grid grid-cols-2 gap-2">
      <Field label="Layer name"><input className={field} name="name" required maxLength={120} defaultValue={layer?.name ?? "Layer"} /></Field>
      <Field label="Layer type"><select className={field} value={kind} disabled={!!layer} onChange={(event) => setKind(event.target.value as Layer["kind"])}>
        {kinds.map((item) => <option value={item} key={item}>{labelOf(item)}</option>)}
      </select></Field>
    </div>
    {(kind === "text" || kind === "motion") && <Field label="Layer text"><textarea className={field} name="copy" maxLength={kind === "motion" ? 280 : 2000} rows={2} defaultValue={layer?.text} /></Field>}
    {(visualMedia || kind === "audio") && <Field label="Project asset"><Assets project={project} value={layer?.asset_id} audio={kind === "audio"} /></Field>}
    {(kind === "shape" || kind === "gradient") && <Field label="Fill"><input type="color" name="colour" defaultValue={layer?.colour ?? "#5654cc"} /></Field>}
    {kind === "device" && <div className="grid grid-cols-2 gap-2">
      <Field label="Mockup"><select className={field} name="device" defaultValue={layer?.device ?? "browser"}>
        {devices.map((item) => <option key={item} value={item}>{labelOf(item)}</option>)}
      </select></Field>
      <Field label="Perspective (°)"><input className={field} name="perspective" type="number" min={-35} max={35} defaultValue={layer?.perspective ?? 0} /></Field>
    </div>}
    {kind !== "audio" ? <div className="grid grid-cols-3 gap-2">
      {([{ label: "X (%)", name: "x", min: -200, max: 300, fallback: 50 }, { label: "Y (%)", name: "y", min: -200, max: 300, fallback: 50 },
        { label: "Width (%)", name: "width", min: 1, max: 200, fallback: 65 }, { label: "Height (%)", name: "height", min: 1, max: 200, fallback: 25 },
        { label: "Rotation (°)", name: "rotation", min: -3600, max: 3600, fallback: 0 }, { label: "Opacity", name: "opacity", min: 0, max: 1, fallback: 1 }] as const).map((control) =>
        <Field key={control.name} label={control.label}><input className={field} name={control.name} type="number" step="any" min={control.min} max={control.max} required
          defaultValue={layer?.transform[control.name] ?? control.fallback} /></Field>)}
    </div> : ["x", "y", "width", "height", "rotation", "opacity"].map((name, index) => <input type="hidden" name={name} key={name} value={[50, 50, 65, 25, 0, 1][index]} />)}
    <details><summary>Timing, keyframes and clipping</summary>
      <Field label="Layer overrides (JSON)"><textarea className={field} name="advanced" rows={4}
        placeholder={'{"start_us":0,"keyframes":[{"property":"opacity","offset_us":400000,"value":1}]}'}
        defaultValue={layer ? JSON.stringify({
          start_us: layer.start_us, end_us: layer.end_us, source_start_us: layer.source_start_us, source_end_us: layer.source_end_us,
          keyframes: layer.keyframes, clip: layer.clip, group: layer.group,
        }, null, 2) : undefined} /></Field>
    </details>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <Button size="sm" variant="secondary">{layer ? "Save layer" : "Add layer"}</Button>
  </form>
}

export default function SceneEditor({ project, state, mode, selectedId, select, onEdited }: {
  project: Project; state: TimelineState; mode: RenderMode; selectedId: string; select: (id: string) => void; onEdited: () => void
}) {
  const [catalog, setCatalog] = useState<{ templates: string[]; skills: string[] }>({templates: [], skills: []})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [asset, setAsset] = useState("")
  const [palette, setPalette] = useState<string[]>([])
  const [layerId, setLayerId] = useState("")
  const scenes = state.timeline.scenes ?? []
  const selected = scenes.find((scene) => scene.id === selectedId) ?? scenes.at(-1)
  const layer = selected?.layers.find((item) => item.id === layerId)
  const brand = state.timeline.brand ?? brandDefaults
  const candidate = Object.fromEntries(colours.slice(0, palette.length).map((key, index) => [key, palette[index]]))

  useEffect(() => {
    const controller = new AbortController()
    void fetch("/api/scenes", { signal: controller.signal }).then(async (response) => {
      if (!response.ok) throw new Error("Could not load scene templates.")
      const data = await response.json()
      if (!controller.signal.aborted) setCatalog(data)
    }).catch((error) => { if (!controller.signal.aborted) setError(error.message) })
    return () => controller.abort()
  }, [])

  async function edit(build: () => object, focus?: string) {
    if (busy) return
    setBusy(true)
    setError("")
    try {
      const receipt = await scenePost<{ scene_ids: string[] }>(project.id, "/edits", { revision: state.revision, edit: build() })
      if (focus) select(focus === "last" ? receipt.scene_ids.at(-1) ?? "" : focus)
      onEdited()
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not edit the scene.")
    } finally { setBusy(false) }
  }

  function createEmpty() {
    const id = crypto.randomUUID()
    const cuts = state.timeline.tracks.flatMap((track) => track.clips.map((clip) => clip.timeline_start_us + clip.source_end_us - clip.source_start_us))
    const start_us = Math.max(0, ...cuts, ...scenes.map((item) => item.start_us + item.duration_us))
    void edit(() => ({ operation: "create", scene: { id, name: "Scene " + (scenes.length + 1), start_us,
      ...outputSize(project.settings.resolution, state.timeline.output_aspect_ratio) } }), id)
  }

  function reorder(index: number, target: number) {
    const ids = scenes.map((item) => item.id)
    if (target < 0 || target >= ids.length) return
    const [id] = ids.splice(index, 1)
    ids.splice(target, 0, id)
    void edit(() => ({ operation: "reorder", scene_ids: ids }), id)
  }

  function layout(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected) return
    const data = new FormData(event.currentTarget)
    void edit(() => ({ operation: data.get("layout"), scene_id: selected.id,
      layer_ids: data.getAll("layers"), group: data.get("group") || null, axis: data.get("axis"), alignment: data.get("alignment") }))
  }

  return <section className="scene-editor">
    <WebsiteCapture project={project} mode={mode} onUseAsset={setAsset} onUsePalette={setPalette} />
    <details className="scene-section" open={!scenes.length}>
      <summary>Templates and scene skills</summary>
      <form key={asset + ":" + catalog.templates.length} className="grid gap-2" onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        void edit(() => {
          const preset = String(data.get("preset"))
          const options = { title: data.get("title"), subtitle: data.get("subtitle"), detail: data.get("detail"),
            duration_us: timestamp(data, "duration"), intensity: Number(data.get("intensity")),
            assets: [data.get("asset"), data.get("second")].filter(Boolean) }
          return catalog.skills.includes(preset) ? { operation: "skill", skill: preset, options }
            : { operation: "template", template: preset, options }
        }, "last")
      }}>
        <Field label="Scene recipe"><select className={field} name="preset" defaultValue={asset ? "website-showcase" : "hero-introduction"} required>
          <optgroup label="Scene skills">{catalog.skills.map((item) => <option value={item} key={item}>{labelOf(item)}</option>)}</optgroup>
          <optgroup label="Templates">{catalog.templates.map((item) => <option value={item} key={item}>{labelOf(item)}</option>)}</optgroup>
        </select></Field>
        <Field label="Title"><input className={field} name="title" maxLength={2000} /></Field>
        <Field label="Subtitle"><input className={field} name="subtitle" maxLength={2000} /></Field>
        <details><summary>Template options</summary>
          <Field label="Detail text or statistic"><input className={field} name="detail" maxLength={2000} /></Field>
          <Field label="Second screen"><Assets project={project} name="second" /></Field>
          <Field label="Scene duration (s)"><input className={field} name="duration" inputMode="decimal" defaultValue="4" required /></Field>
          <Field label="Animation intensity"><input name="intensity" type="range" min={0} max={1} step={0.05} defaultValue={0.65} /></Field>
        </details>
        <Field label="Screen asset"><Assets project={project} value={asset} /></Field>
        <Button size="sm" disabled={busy || !catalog.templates.length}>Create from recipe</Button>
      </form>
    </details>
    <details className="scene-section"><summary>Brand settings</summary>
      <BrandForm key={JSON.stringify([brand, palette])} project={project} brand={{...brand, ...candidate}}
        save={(brand) => void edit(() => ({ operation: "brand", brand }))} />
    </details>
    <details className="scene-section"><summary>Storyboard</summary>
      <StoryboardForm key={JSON.stringify(state.timeline.storyboard)} board={state.timeline.storyboard} project={project} templates={catalog.templates}
        save={(storyboard) => void edit(() => ({ operation: "storyboard", storyboard }))}
        build={(storyboard, replace) => void edit(() => [{ operation: "storyboard", storyboard }, { operation: "build_storyboard", replace }], "last")} />
    </details>
    <div className="scene-buttons"><Button size="sm" type="button" variant="outline" disabled={busy} onClick={createEmpty}>Add empty scene</Button></div>
    {scenes.length > 0 && <ul className="scene-list" aria-label="Scene library">{scenes.map((scene) => <li key={scene.id}>
      <button type="button" onClick={() => select(scene.id)} aria-pressed={selected?.id === scene.id}>
        <span>{scene.name}</span><small>{seconds(scene.start_us)}–{seconds(scene.start_us + scene.duration_us)} s</small>
      </button>
    </li>)}</ul>}
    {selected && <div className="grid gap-3" key={`${selected.id}:${state.revision}`}>
      <details open className="scene-section"><summary>Scene properties</summary>
        <form className="grid gap-2" onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          void edit(() => {
            const duration_us = timestamp(data, "duration")
            const kind = data.get("transition")
            return { operation: "edit", scene: {...selected, name: data.get("name"), start_us: timestamp(data, "start"),
              width: Number(data.get("width")), height: Number(data.get("height")), duration_us,
              content_duration_us: Math.max(selected.content_duration_us ?? selected.duration_us, selected.content_offset_us + duration_us),
              background: {...selected.background, colour: data.has("custom") ? data.get("background") : null, transparent: data.has("transparent")},
              transition: kind ? {kind, duration_us: Math.min(duration_us, timestamp(data, "transitionTime"))} : null} }
          })
        }}>
          <Field label="Scene name"><input className={field} name="name" defaultValue={selected.name} maxLength={120} required /></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Start (s)"><input className={field} name="start" defaultValue={seconds(selected.start_us)} inputMode="decimal" required /></Field>
            <Field label="Duration (s)"><input className={field} name="duration" defaultValue={seconds(selected.duration_us)} inputMode="decimal" required /></Field>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Canvas width"><input className={field} name="width" type="number" min={64} max={3840} defaultValue={selected.width} required /></Field>
            <Field label="Canvas height"><input className={field} name="height" type="number" min={64} max={3840} defaultValue={selected.height} required /></Field>
          </div>
          <div className="scene-buttons">
            <label><input type="checkbox" name="custom" defaultChecked={!!selected.background.colour} /> Custom background</label>
            <input type="color" name="background" aria-label="Background colour" defaultValue={selected.background.colour ?? brand.background} />
            <label><input type="checkbox" name="transparent" defaultChecked={selected.background.transparent} /> Transparent</label>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Entrance"><select className={field} name="transition" defaultValue={selected.transition?.kind ?? ""}>
              <option value="">Cut</option><option value="crossfade">Crossfade</option><option value="fade">Fade in</option><option value="slide">Slide</option><option value="wipe">Wipe</option>
            </select></Field>
            <Field label="Entrance time (s)"><input className={field} name="transitionTime" defaultValue={seconds(selected.transition?.duration_us ?? 350_000)} /></Field>
          </div>
          <Button size="sm" variant="secondary" disabled={busy}>Save scene</Button>
        </form>
        <div className="scene-buttons">
          <Button size="sm" type="button" variant="outline" onClick={() => reorder(scenes.indexOf(selected), scenes.indexOf(selected) - 1)} disabled={busy || scenes[0] === selected}>Move earlier</Button>
          <Button size="sm" type="button" variant="outline" onClick={() => reorder(scenes.indexOf(selected), scenes.indexOf(selected) + 1)} disabled={busy || scenes.at(-1) === selected}>Move later</Button>
          <Button size="sm" type="button" variant="outline" disabled={busy} onClick={() => void edit(() => ({ operation: "duplicate", scene_id: selected.id }), "last")}>Duplicate</Button>
          <Button size="sm" type="button" variant="outline" disabled={busy} onClick={() => void edit(() => ({ operation: "delete", scene_id: selected.id }))}>Delete</Button>
        </div>
        <form className="scene-buttons" onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          void edit(() => ({ operation: "split", scene_id: selected.id, time_us: timestamp(data, "split") }))
        }}>
          <Field label="Split at scene time (s)"><input className={field} name="split" defaultValue={seconds(Math.floor(selected.duration_us / 2))} required /></Field>
          <Button size="sm" variant="outline" disabled={busy}>Split</Button>
        </form>
      </details>
      <details className="scene-section"><summary>Override scene brand</summary>
        <BrandForm project={project} brand={selected.brand ?? brand}
          save={(brand) => void edit(() => ({ operation: "edit", scene: {...selected, brand} }))} />
        {selected.brand && <Button size="sm" type="button" variant="outline" onClick={() => void edit(() => ({
          operation: "edit", scene: {...selected, brand: null},
        }))}>Use project brand</Button>}
      </details>
      <details open className="scene-section"><summary>Layer hierarchy</summary>
        <form className="grid gap-2" onSubmit={layout}>
          {selected.layers.toReversed().map((item) => <div className="scene-buttons" key={item.id}>
            <input type="checkbox" aria-label={`Select ${item.name} for layout`} name="layers" value={item.id} />
            <Button size="sm" type="button" aria-pressed={layer?.id === item.id} variant={layer?.id === item.id ? "secondary" : "ghost"} onClick={() => setLayerId(item.id)}>
              {item.group ? item.group + " / " : ""}{item.name}
            </Button>
          </div>)}
          {!!selected.layers.length && <details><summary>Group, align or distribute</summary>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Layout"><select className={field} name="layout"><option value="group">Group</option><option value="align">Align</option><option value="distribute">Distribute</option></select></Field>
              <Field label="Group name"><input className={field} name="group" maxLength={120} /></Field>
              <Field label="Axis"><select className={field} name="axis"><option value="x">Horizontal</option><option value="y">Vertical</option></select></Field>
              <Field label="Align to"><select className={field} name="alignment"><option value="center">Centre</option><option value="min">Start</option><option value="max">End</option></select></Field>
            </div>
            <Button size="sm" variant="secondary" disabled={busy}>Apply layout</Button>
          </details>}
        </form>
        {layer && <div className="scene-buttons">
          <Button size="sm" type="button" variant="outline" disabled={busy || selected.layers.at(-1) === layer} onClick={() => void edit(() => ({ operation: "order_layer", scene_id: selected.id, layer_id: layer.id, index: selected.layers.indexOf(layer) + 1 }))}>Raise</Button>
          <Button size="sm" type="button" variant="outline" disabled={busy || selected.layers[0] === layer} onClick={() => void edit(() => ({ operation: "order_layer", scene_id: selected.id, layer_id: layer.id, index: selected.layers.indexOf(layer) - 1 }))}>Lower</Button>
          <Button size="sm" type="button" variant="outline" disabled={busy} onClick={() => void edit(() => ({ operation: "delete_layer", scene_id: selected.id, layer_id: layer.id }))}>Delete layer</Button>
          <Button size="sm" type="button" variant="outline" onClick={() => setLayerId("")}>New layer</Button>
        </div>}
        <fieldset className="grid gap-2" disabled={busy}><LayerForm key={layer?.id ?? "new"} project={project} layer={layer}
          save={(value) => void edit(() => ({ operation: layer ? "edit_layer" : "add_layer", scene_id: selected.id, layer: value }))} /></fieldset>
      </details>
    </div>}
    {selected && <ExportPanel key={selected.id} projectId={project.id} revision={state.revision} enabled={!busy} mode={mode} preview
      startPreview={(id, revision, mode) => previewScene(id, revision, mode, selected.id)} label="Render scene preview" />}
    {error && <p role="alert" className="text-destructive">{error}</p>}
  </section>
}
