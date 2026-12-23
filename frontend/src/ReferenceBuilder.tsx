import { useState } from "react"
import { Button } from "@/components/ui/button"
import {
  asTemplate,
  type Category,
  type EditRecipe,
  type PortableTemplate,
  type SavedTemplate,
  type Starter,
} from "./lib/shortTemplates"
import { libraryRequest, postTemplate, previewUrl } from "./lib/templateLibrary"

type Analysis = {
  template: PortableTemplate
  frames: number
  sampled_us: number
  observations: { technique: string; finding: string; limitation: string; confidence: number }[]
}

const categories: Category[] = ["Custom", "Anime", "Cinematic", "Podcast", "Gaming", "Product"]
const presets: Record<Category, Partial<EditRecipe>> = {
  Custom: {},
  Anime: {
    intensity: "aggressive",
    grade: "high-contrast",
    tracking: "action",
    background: "blur",
    typography: "pop",
  },
  Gaming: { intensity: "aggressive", tracking: "action", beat_sync: true, transitions: "scale" },
  Cinematic: {
    intensity: "cinematic",
    grade: "cinematic",
    stabilize: true,
    transitions: "fade_through_colour",
  },
  Podcast: {
    intensity: "minimal",
    tracking: "face",
    background: "blur",
    typography: "fade",
    normalize: true,
  },
  Product: {
    intensity: "balanced",
    grade: "clean-product",
    tracking: "center",
    transitions: "crossfade",
    shake: 0,
  },
}
const fresh = (category: Category = "Custom"): PortableTemplate => ({
  schema_version: 1,
  name: "My " + category.toLowerCase() + " edit",
  category,
  recipe: { schema_version: 1, intensity: "balanced", background: "crop", ...presets[category] },
})
const captionDefaults = { x: 50, y: 79, size: 42, colour: "#FFFFFF", bold: true, outline: 2 }
const pretty = (s: string) =>
  s
    .replaceAll("_", " ")
    .replaceAll("-", " ")
    .replace(/^./, (c) => c.toUpperCase())

function Choices({
  label,
  value,
  options,
  update,
}: {
  label: string
  value?: string | null
  options: string[]
  update: (value: string) => void
}) {
  return (
    <label>
      {label}
      <select value={value ?? ""} onChange={(e) => update(e.target.value)}>
        {options.map((option) => (
          <option key={option} value={option}>
            {option ? pretty(option) : "Preset default"}
          </option>
        ))}
      </select>
    </label>
  )
}

function RecipeFields({ recipe, change }: { recipe: EditRecipe; change: (v: EditRecipe) => void }) {
  const set = (v: Partial<EditRecipe>) => change({ ...recipe, ...v })
  const caption = recipe.caption
  const patch = (v: Partial<typeof captionDefaults>) =>
    set({ caption: { ...captionDefaults, ...caption, ...v } })
  const minimal = recipe.intensity === "minimal",
    cinematic = recipe.intensity === "cinematic"
  const options: [keyof EditRecipe, string, string[]][] = [
    ["intensity", "Intensity", ["minimal", "balanced", "aggressive", "cinematic"]],
    ["background", "Composition", ["template", "crop", "blur", "fill"]],
    ["tracking", "Camera", ["", "template", "auto", "face", "action", "center"]],
    [
      "transitions",
      "Transition",
      ["", "context", "off", "crossfade", "wipe", "scale", "fade_through_colour"],
    ],
    ["speed", "Speed", ["", "off", "auto", "slow_motion"]],
    ["typography", "Caption motion", ["", "template", "fade", "slide", "pop", "reveal"]],
    [
      "grade",
      "Color grade",
      [
        "",
        "natural",
        "cinematic",
        "teal-and-orange",
        "warm-film",
        "cool-documentary",
        "vintage",
        "high-contrast",
        "soft-portrait",
        "monochrome",
        "silver-print",
        "clean-product",
      ],
    ],
    ["effect", "Visual effect", ["", "vignette", "film-grain", "glow", "diffusion", "letterbox"]],
  ]
  const switches = [
    ["beat_sync", "Sync cuts to beats", !minimal],
    ["stabilize", "Stabilize", cinematic],
    ["sound_effects", "Sound accents", !minimal && !cinematic],
    ["normalize", "Normalize audio", true],
    ["ducking", "Duck added music", true],
  ] as const
  return (
    <>
      <div className="learn-fields">
        {options.map(([key, label, values]) => (
          <Choices
            key={key}
            label={label}
            value={recipe[key] as string}
            options={values}
            update={(v) => set({ [key]: v || undefined })}
          />
        ))}
        <label>
          Cut spacing (ms)
          <input
            type="number"
            min={900}
            max={30000}
            placeholder="Follow scenes"
            value={recipe.shot_interval_ms ?? ""}
            onChange={(e) => set({ shot_interval_ms: e.target.value ? +e.target.value : null })}
          />
        </label>
        <label>
          Peak zoom
          <input
            type="number"
            min={1}
            max={1.5}
            step="any"
            placeholder="Preset"
            value={recipe.zoom ?? ""}
            onChange={(e) => set({ zoom: e.target.value ? +e.target.value : undefined })}
          />
        </label>
        <label>
          Impact shake
          <input
            type="number"
            min={0}
            max={1}
            step="any"
            placeholder="Preset"
            value={recipe.shake ?? ""}
            onChange={(e) => set({ shake: e.target.value ? +e.target.value : undefined })}
          />
        </label>
      </div>
      <div className="learn-flags">
        {switches.map(([key, label, fallback]) => (
          <label key={key}>
            <input
              type="checkbox"
              checked={recipe[key] ?? fallback}
              onChange={(e) => set({ [key]: e.target.checked })}
            />
            {label}
          </label>
        ))}
        <label>
          <input
            type="checkbox"
            checked={!!caption}
            onChange={(e) => set({ caption: e.target.checked ? captionDefaults : null })}
          />
          Style captions
        </label>
      </div>
      {caption && (
        <div className="learn-fields">
          <label>
            Center from left (%)
            <input
              type="number"
              min={10}
              max={90}
              value={caption.x}
              onChange={(e) => patch({ x: +e.target.value })}
            />
          </label>
          <label>
            Height from top (%)
            <input
              type="number"
              min={10}
              max={90}
              value={caption.y}
              onChange={(e) => patch({ y: +e.target.value })}
            />
          </label>
          <label>
            Text size
            <input
              type="number"
              min={18}
              max={86}
              value={caption.size}
              onChange={(e) => patch({ size: +e.target.value })}
            />
          </label>
          <label>
            Outline
            <input
              type="number"
              min={0}
              max={8}
              value={caption.outline}
              onChange={(e) => patch({ outline: +e.target.value })}
            />
          </label>
          <label>
            Text color
            <input type="color" value={caption.colour} onChange={(e) => patch({ colour: e.target.value })} />
          </label>
          <label>
            <input
              type="checkbox"
              checked={caption.bold}
              onChange={(e) => patch({ bold: e.target.checked })}
            />{" "}
            Bold
          </label>
        </div>
      )}
    </>
  )
}

export default function ReferenceBuilder({
  entries,
  start,
  saved,
  libraryError,
}: {
  entries: SavedTemplate[]
  start: (item: Starter) => void
  saved: () => void
  libraryError: string
}) {
  const [draft, edit] = useState(() => fresh())
  const [entry, select] = useState<SavedTemplate>()
  const [history, versions] = useState<number[]>([])
  const [report, reportAnalysis] = useState<Analysis>()
  const [busy, stage] = useState("")
  const [error, fail] = useState("")
  const [reference, choose] = useState<File>()
  const [source, footage] = useState<File>()
  const [subtitles, attach] = useState<File>()
  const [offset, seek] = useState(0)
  const [seconds, span] = useState(60)
  const current = history[0]
  const changed = !entry || JSON.stringify(entry.template) !== JSON.stringify(draft)
  function show(item?: SavedTemplate) {
    select(item)
    edit(item?.template ?? fresh())
    reportAnalysis(undefined)
    fail("")
  }
  async function run(message: string, action: () => Promise<void>) {
    stage(message)
    fail("")
    try {
      await action()
    } catch (e) {
      fail(e instanceof Error ? e.message : "Template operation failed.")
    } finally {
      stage("")
    }
  }
  function open(id: string) {
    const item = entries.find((e) => e.id === id)
    if (!item) {
      show()
      versions([])
      return
    }
    void run("Opening library", async () => {
      const all = await libraryRequest<number[]>("/" + id)
      const latest = all[0]
      show(
        latest === item.version
          ? item
          : {
              id,
              version: latest,
              template: await libraryRequest<PortableTemplate>("/" + id + "/" + latest),
            },
      )
      versions(all)
    })
  }
  function analyze() {
    if (!reference) return
    void run("Sampling reference picture and sound", async () => {
      const query = new URLSearchParams({
        filename: reference.name,
        category: draft.category,
        start_us: String(Math.round(offset * 1e6)),
        sample_us: String(Math.round(seconds * 1e6)),
      })
      const result = await libraryRequest<Analysis>("/analyze?" + query, {
        method: "POST",
        body: reference,
        headers: { "Content-Type": "application/octet-stream" },
      })
      reportAnalysis(result)
      edit({ ...result.template, name: draft.name })
    })
  }
  function save(copy: boolean) {
    void run("Rendering the template preview locally", async () => {
      const version = await postTemplate<SavedTemplate>("", {
        template: draft,
        ...(entry && !copy ? { id: entry.id, expected_version: current } : {}),
      })
      select(version)
      edit(version.template)
      versions([version.version, ...(copy ? [] : history)])
      window.dispatchEvent(new Event("reelio-template-saved"))
      saved()
    })
  }
  async function importFile(file: File) {
    await run("Checking template", async () => {
      if (file.size > 64 * 1024) throw new Error("Choose a Reelio template JSON file under 64 KiB.")
      const template = await postTemplate<PortableTemplate>("/check", JSON.parse(await file.text()))
      show()
      versions([])
      edit(template)
    })
  }
  function download() {
    if (!entry) return
    const link = document.createElement("a")
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(entry.template, null, 2)], { type: "application/json" }),
    )
    link.download = "reelio-template-v" + entry.version + ".json"
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  return (
    <section className="reference-builder" aria-label="Template builder">
      <div className="learn-heading">
        <div>
          <h3>Template builder</h3>
          <p>
            Start from a reference or design a look from scratch. Only editing settings travel with your
            template.
          </p>
        </div>
        <label>
          Template library
          <select disabled={!!busy} value={entry?.id ?? ""} onChange={(e) => open(e.target.value)}>
            <option value="">New template</option>
            {entries.map((t) => (
              <option key={t.id} value={t.id}>
                {t.template.name} · v{t.version}
              </option>
            ))}
          </select>
        </label>
      </div>
      <fieldset disabled={!!busy} className="learn-body">
        <div className="learn-editor">
          <div className="learn-fields">
            <label>
              Template name
              <input
                maxLength={80}
                value={draft.name}
                onChange={(e) => edit({ ...draft, name: e.target.value })}
              />
            </label>
            <label>
              Style family
              <select
                value={draft.category}
                onChange={(e) => {
                  const category = e.target.value as Category
                  edit(
                    !report &&
                      !entry &&
                      JSON.stringify(draft.recipe) === JSON.stringify(fresh(draft.category).recipe)
                      ? {
                          ...fresh(category),
                          name: draft.name === fresh(draft.category).name ? fresh(category).name : draft.name,
                        }
                      : { ...draft, category },
                  )
                }}
              >
                {categories.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
            {entry && (
              <label>
                Version
                <select
                  value={entry.version}
                  onChange={(e) => {
                    const version = +e.target.value
                    void run("Loading version", async () =>
                      show({
                        ...entry,
                        version,
                        template: await libraryRequest("/" + entry.id + "/" + version),
                      }),
                    )
                  }}
                >
                  {history.map((v) => (
                    <option value={v} key={v}>
                      v{v}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <div className="learn-reference">
            <label>
              Reference video
              <input
                type="file"
                accept="video/*,.mkv"
                onChange={(e) => {
                  choose(e.target.files?.[0])
                  reportAnalysis(undefined)
                }}
              />
            </label>
            <div className="learn-fields">
              <label>
                Start (s)
                <input type="number" min={0} value={offset} onChange={(e) => seek(+e.target.value)} />
              </label>
              <label>
                Sample (s)
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={seconds}
                  onChange={(e) => span(+e.target.value)}
                />
              </label>
              <Button
                variant="secondary"
                disabled={!reference || offset < 0 || seconds < 1 || seconds > 120}
                onClick={analyze}
              >
                Analyze reference
              </Button>
            </div>
          </div>
          {report && (
            <details open className="learn-evidence">
              <summary>
                {report.frames} frames sampled over {(report.sampled_us / 1e6).toFixed(1)} seconds · Estimated
                confidence
              </summary>
              {report.observations.map((item) => (
                <div key={item.technique}>
                  <strong>
                    {item.technique} · {Math.round(100 * item.confidence)}%
                  </strong>
                  <span>
                    {item.finding}
                    <small>{item.limitation}</small>
                  </span>
                </div>
              ))}
            </details>
          )}
          <h4>Editing recipe</h4>
          <RecipeFields recipe={draft.recipe} change={(recipe) => edit({ ...draft, recipe })} />
          <div className="shorts-actions">
            <Button
              disabled={!draft.name.trim() || (!changed && current === entry?.version)}
              onClick={() => save(false)}
            >
              {entry ? "Save new version" : "Save template"}
            </Button>
            {entry && (
              <Button variant="outline" onClick={() => save(true)}>
                Save a copy
              </Button>
            )}
            <label className="learn-import">
              Import JSON
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ""
                  if (file) void importFile(file)
                }}
              />
            </label>
          </div>
        </div>
        <aside>
          {entry ? (
            <>
              <video
                key={previewUrl(entry)}
                aria-label="Template preview"
                src={previewUrl(entry)}
                muted
                playsInline
                autoPlay
                loop
                controls
              />
              <strong>
                {entry.template.name} · v{entry.version}
              </strong>
              <small>
                {changed
                  ? "Showing the saved version. Save to render changes."
                  : "Local demo footage. Add subtitles to the source to use caption styling."}
              </small>
              <Button variant="outline" onClick={download}>
                Export JSON
              </Button>
              <label>
                New source video
                <input type="file" accept="video/*,.mkv" onChange={(e) => footage(e.target.files?.[0])} />
              </label>
              <label>
                Source subtitles (optional)
                <input type="file" accept=".srt,.vtt,.json" onChange={(e) => attach(e.target.files?.[0])} />
              </label>
              <Button
                disabled={!source || changed}
                onClick={() => {
                  if (!source) return
                  if (
                    reference &&
                    source.name === reference.name &&
                    source.size === reference.size &&
                    source.lastModified === reference.lastModified
                  ) {
                    fail("Choose a different source video.")
                    return
                  }
                  start({ template: asTemplate(entry), file: source, auto: true, subtitles })
                }}
              >
                Create video from template
              </Button>
            </>
          ) : (
            <>
              <h4>Local preview</h4>
              <p>
                Save a version to see your recipe on an animated landscape. Then select a different video to
                create an editable cut.
              </p>
            </>
          )}
          {busy && <p role="status">{busy}…</p>}
          {(error || libraryError) && <p role="alert">{error || libraryError}</p>}
        </aside>
      </fieldset>
    </section>
  )
}
