import { useEffect, useRef, useState } from "react"
import { importAsset, type MediaAsset } from "@/lib/projects"
import { uploadLongRecording } from "@/lib/clipping"
import { byId, incomplete, categories, groups, type Template, type Look } from "@/lib/shortTemplates"
import { modes, type Background } from "@/lib/background"
import { TemplateVideo } from "@/ReadyTemplates"
import BackgroundEditor from "@/BackgroundEditor"

export function TemplateSelect({ id, choose }: { id: string; choose: (t: Template) => void }) {
  return (
    <div className="look-picker">
      <TemplateVideo id={id} />
      <label>
        Production template
        <select value={id} onChange={(e) => choose(byId[e.target.value])}>
          {groups.map((group) => (
            <optgroup key={group} label={group}>
              {categories[group].map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        <small>{byId[id]?.needs}</small>
      </label>
    </div>
  )
}

export function LookOptions({
  project,
  asset,
  look,
  change,
  assets,
  setup = false,
  quick = false,
}: {
  project: string
  asset: MediaAsset
  look: Look
  change: (v: Look) => void
  assets?: MediaAsset[]
  setup?: boolean
  quick?: boolean
}) {
  const t = look.template_id ? byId[look.template_id] : undefined
  const bg = look.background
  const [cinematic, setCinematic] = useState(t?.id === "cinematic-blur")
  const [status, report] = useState("")
  const [error, fail] = useState("")
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  function select(mode: string) {
    setCinematic(mode === "cinematic")
    const width = look.width ?? 720
    if (mode === "template" || mode === "crop")
      return change({ ...look, crop: mode === "crop", background: undefined, clear_background: true })
    const background =
      mode === "cinematic"
        ? byId["cinematic-blur"].background
        : mode === "still"
          ? byId["standstill-source"].background
          : byId["classic-blur"].background
    change({
      ...look,
      crop: false,
      clear_background: false,
      background: {
        ...(background as Background),
        width,
        mode: mode === "cinematic" ? "blur" : (mode as Background["mode"]),
        asset_id: mode === "still" ? asset.id : null,
        blur: ["fill", "image", "video", "still", "mirror"].includes(mode) ? 0 : (background?.blur ?? 55),
      },
    })
  }
  const face = t?.composition === "facecam"
  function media(id: string) {
    if (face) change({ ...look, facecam_id: id })
    else if (bg) change({ ...look, background: { ...bg, asset_id: id } })
  }
  async function upload(file: File) {
    // Never apply the old asset while a replacement is being imported.
    if (face) change({ ...look, facecam_id: undefined })
    else if (bg) change({ ...look, background: { ...bg, asset_id: null } })
    const c = new AbortController()
    active.current = c
    report("Importing…")
    fail("")
    try {
      const a =
        file.size >= 64 * 1024 * 1024
          ? await uploadLongRecording(project, file, c.signal, false, (f) =>
              report(`Importing · ${Math.round(f * 100)}%`),
            )
          : await importAsset(project, file, c.signal)
      if (a.kind !== (face ? "video" : bg?.mode)) throw new Error("Choose the matching media type.")
      if (face && (a.duration_us ?? 0) < (asset.duration_us ?? 0))
        throw new Error("The facecam must cover the recording.")
      if (!c.signal.aborted) media(a.id)
    } catch (e) {
      if (!c.signal.aborted) fail(e instanceof Error ? e.message : "Import failed.")
    } finally {
      report("")
      active.current = null
    }
  }
  const show = look.showcase ?? {
    channel: "Reelio",
    still_us: 0,
    dim: 0.48,
    window: 0.94,
    headline: "",
    handle: "",
  }
  return (
    <div className="production-settings">
      <fieldset disabled={!!status}>
        <label>
          Vertical resolution
          <select
            value={look.width ?? 720}
            onChange={(e) => {
              const width = +e.target.value as 720 | 1080
              change({ ...look, width, background: bg ? { ...bg, width } : undefined })
            }}
          >
            <option value={720}>720 × 1280</option>
            <option value={1080}>1080 × 1920</option>
          </select>
        </label>
        {!t?.composition && (
          <label>
            Vertical layout
            <select
              value={
                look.crop ? "crop" : cinematic && bg?.mode === "blur" ? "cinematic" : (bg?.mode ?? "template")
              }
              onChange={(e) => select(e.target.value)}
            >
              {!t?.background && <option value="template">Template camera</option>}
              {Object.entries(modes).map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
              <option value="crop">Full-Screen Crop</option>
              <option value="cinematic">Cinematic Blur</option>
            </select>
          </label>
        )}
        {((face && !setup) || bg?.mode === "image" || bg?.mode === "video") && (
          <label>
            {face ? "Synchronized facecam" : "Background media"}
            {assets ? (
              <select
                value={(face ? look.facecam_id : bg?.asset_id) ?? ""}
                onChange={(e) => media(e.target.value)}
              >
                <option disabled value="">
                  Choose from Media library
                </option>
                {assets
                  .filter((a) => a.kind === (face ? "video" : bg?.mode) && a.id !== asset.id)
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.filename}
                    </option>
                  ))}
              </select>
            ) : (
              <input
                type="file"
                accept={bg?.mode === "image" ? "image/*" : "video/*"}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (file) void upload(file)
                }}
              />
            )}
            {!incomplete(look) && <small>Media linked</small>}
          </label>
        )}
        {!setup && t?.composition === "showcase" && (
          <>
            <label>
              Channel name
              <input
                maxLength={32}
                value={show.channel}
                onChange={(e) => change({ ...look, showcase: { ...show, channel: e.target.value } })}
              />
            </label>
            <label>
              Headline
              <input
                maxLength={52}
                value={show.headline}
                onChange={(e) => change({ ...look, showcase: { ...show, headline: e.target.value } })}
              />
            </label>
            <label>
              Source still (s)
              <input
                type="number"
                min={0}
                step={0.1}
                value={show.still_us / 1e6}
                onChange={(e) =>
                  change({ ...look, showcase: { ...show, still_us: Math.round(+e.target.value * 1e6) } })
                }
              />
            </label>
            <label>
              Dimming
              <input
                type="range"
                value={show.dim * 100}
                onChange={(e) => change({ ...look, showcase: { ...show, dim: +e.target.value / 100 } })}
              />
            </label>
            <label>
              Window
              <input
                type="range"
                min={50}
                value={show.window * 100}
                onChange={(e) => change({ ...look, showcase: { ...show, window: +e.target.value / 100 } })}
              />
            </label>
          </>
        )}
        {!quick && t && (t.style.opening || (t.style.motion_intensity ?? 0.15) > 0) && (
          <label>
            Opening text
            <input
              maxLength={180}
              placeholder="Optional"
              value={look.hook ?? ""}
              onChange={(e) => change({ ...look, hook: e.target.value })}
            />
          </label>
        )}
      </fieldset>
      {status && (
        <button type="button" onClick={() => active.current?.abort()}>
          {status} · Cancel
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {bg && (
        <details open={quick || undefined}>
          <summary>Adjust background and foreground</summary>
          <BackgroundEditor
            compact
            value={bg}
            assets={assets ?? [asset]}
            disabled={!!status}
            change={(value) => change({ ...look, background: value ?? undefined })}
          />
        </details>
      )}
    </div>
  )
}
