import { useEffect, useRef, useState } from "react"
import { importAsset, type MediaAsset } from "@/lib/projects"
import { uploadLongRecording } from "@/lib/clipping"
import {
  byId,
  incomplete,
  categories,
  groups,
  type Template,
  type Look,
  type EditRecipe,
} from "@/lib/shortTemplates"
import { modes, type Background } from "@/lib/background"
import { TemplateVideo } from "@/ReadyTemplates"
import { useLibrary } from "./lib/templateLibrary"
import BackgroundEditor from "@/BackgroundEditor"

export function TemplateSelect({
  id,
  choose,
  origin,
}: {
  id: string
  choose: (t: Template) => void
  origin?: EditRecipe["origin"]
}) {
  const { templates } = useLibrary()
  const key = origin ? origin.id + "/" + origin.version : id
  return (
    <div className="look-picker">
      <TemplateVideo id={id} saved={origin} />
      <label>
        Production template
        <select
          value={key}
          onChange={(e) =>
            choose(
              byId[e.target.value] ??
                templates.find((t) => t.saved?.id + "/" + t.saved?.version === e.target.value)!,
            )
          }
        >
          {origin &&
            !templates.some((t) => t.saved?.id === origin.id && t.saved.version === origin.version) && (
              <option value={key}>
                {origin.name} · v{origin.version}
              </option>
            )}
          {!!templates.length && (
            <optgroup label="My templates">
              {templates.map((t) => (
                <option key={t.saved!.id} value={t.saved!.id + "/" + t.saved!.version}>
                  {t.name} · v{t.saved!.version}
                </option>
              ))}
            </optgroup>
          )}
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
        <small>{origin ? "Custom template · v" + origin.version : byId[id]?.needs}</small>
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
  canvasActive = false,
  setup = false,
  quick = false,
}: {
  project: string
  asset: MediaAsset
  look: Look
  change: (v: Look) => void
  assets?: MediaAsset[]
  canvasActive?: boolean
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
  const recipe = look.recipe
  const patchRecipe = (values: Partial<EditRecipe>) => {
    if (recipe) change({ ...look, recipe: { ...recipe, ...values } })
  }
  async function importMusic(file: File) {
    if (!recipe) return
    const c = new AbortController()
    active.current = c
    change({ ...look, importingMusic: true })
    report("Importing soundtrack…")
    fail("")
    let music_id = recipe.music_id
    try {
      const media = await importAsset(project, file, c.signal)
      if (!media.has_audio || !media.duration_us) throw new Error("Choose a local soundtrack with audio.")
      music_id = media.id
    } catch (e) {
      if (!c.signal.aborted) fail(e instanceof Error ? e.message : "Soundtrack import failed.")
    } finally {
      change({ ...look, importingMusic: undefined, recipe: { ...recipe, music_id } })
      report("")
      active.current = null
    }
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
        {canvasActive ? <small>Set resolution in Canvas controls.</small> : <label>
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
        </label>}
        {!t?.composition && (
          <label>
            {canvasActive ? "Background layout" : "Vertical layout"}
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
        {!quick && (
          <label>
            Editing intensity
            <select
              value={recipe?.intensity ?? ""}
              onChange={(e) => {
                const intensity = e.target.value as EditRecipe["intensity"]
                change({
                  ...look,
                  recipe: intensity
                    ? {
                        schema_version: 1,
                        intensity,
                        music_id: recipe?.music_id,
                        ...(recipe?.origin
                          ? {
                              origin: recipe.origin,
                              caption: recipe.caption,
                              effect: recipe.effect,
                              shot_interval_ms: recipe.shot_interval_ms,
                              grade: recipe.grade,
                              normalize: recipe.normalize,
                            }
                          : {}),
                      }
                    : undefined,
                })
              }}
            >
              <option value="">Template defaults</option>
              <option value="minimal">Minimal</option>
              <option value="balanced">Balanced</option>
              <option value="aggressive">Aggressive</option>
              <option value="cinematic">Cinematic</option>
            </select>
          </label>
        )}
        {!quick && recipe && (
          <div className="recipe-controls">
            <p>
              {
                {
                  minimal: "Light caption fades and the template camera.",
                  balanced: "Measured cuts, tracking and gentle impact zooms.",
                  aggressive: "Faster cuts, stronger zooms and impact shakes.",
                  cinematic: "Stabilized footage, cinematic grade and slower highlights.",
                }[recipe.intensity]
              }
            </p>
            <label>
              Soundtrack
              {assets ? (
                <select
                  value={recipe.music_id ?? ""}
                  onChange={(e) => patchRecipe({ music_id: e.target.value || null })}
                >
                  <option value="">Source audio only</option>
                  {assets
                    .filter((a) => a.has_audio && a.id !== asset.id)
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.filename}
                      </option>
                    ))}
                </select>
              ) : (
                <input
                  type="file"
                  accept="audio/*"
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (f) void importMusic(f)
                    e.target.value = ""
                  }}
                />
              )}
            </label>
            {!assets && recipe.music_id && (
              <button type="button" onClick={() => patchRecipe({ music_id: null })}>
                Remove linked soundtrack
              </button>
            )}
            <details>
              <summary>Timing, motion and sound</summary>
              <label>
                Speed ramps
                <select
                  disabled={face}
                  value={
                    face
                      ? "off"
                      : (recipe.speed ??
                        (recipe.intensity === "minimal"
                          ? "off"
                          : recipe.intensity === "cinematic"
                            ? "slow_motion"
                            : "auto"))
                  }
                  onChange={(e) => patchRecipe({ speed: e.target.value as EditRecipe["speed"] })}
                >
                  <option value="auto">Action peaks</option>
                  <option value="off">Off</option>
                  <option value="slow_motion">Slow motion at highlights</option>
                </select>
              </label>
              <label>
                Transitions
                <select
                  value={recipe.transitions ?? (recipe.intensity === "minimal" ? "off" : "context")}
                  onChange={(e) => patchRecipe({ transitions: e.target.value as EditRecipe["transitions"] })}
                >
                  <option value="context">Match each scene</option>
                  <option value="off">Hard cuts</option>
                  <option value="crossfade">Crossfade</option>
                  <option value="wipe">Wipe</option>
                  <option value="scale">Scale</option>
                  <option value="fade_through_colour">Fade through black</option>
                </select>
              </label>
              <label>
                Caption animation
                <select
                  value={
                    recipe.typography ??
                    { minimal: "fade", balanced: "pop", aggressive: "slide", cinematic: "fade" }[
                      recipe.intensity
                    ]
                  }
                  onChange={(e) => patchRecipe({ typography: e.target.value as EditRecipe["typography"] })}
                >
                  {["template", "fade", "pop", "slide", "reveal"].map((k) => (
                    <option key={k} value={k}>
                      {k}
                    </option>
                  ))}
                </select>
              </label>
              {(
                [
                  ["beat_sync", "Cut on beats", recipe.intensity !== "minimal"],
                  ["stabilize", "Stabilize footage", recipe.intensity === "cinematic"],
                  ["sound_effects", "Sound effects", ["aggressive", "balanced"].includes(recipe.intensity)],
                  ["ducking", "Lower music under speech", true],
                ] as const
              ).map(([key, label, defaultValue]) => (
                <label key={key}>
                  <input
                    type="checkbox"
                    checked={recipe[key] ?? defaultValue}
                    onChange={(e) => patchRecipe({ [key]: e.target.checked })}
                  />
                  {label}
                </label>
              ))}
            </details>
            <small>
              Beat cuts use recurring onsets in the soundtrack or source. Speed changes avoid timed dialogue.
            </small>
          </div>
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
