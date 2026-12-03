import { useEffect, useState, type FormEvent, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import { ProjectRequestError, type Project } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"
import {
  correctTranscript, defaultStyle, deleteText, generateCaptions, getTranscript, getTranscription,
  loadTypography, modelSizes, presets, saveText, startTranscription, styleText,
  type ModelSizes, type TextElement, type TextStyle, type Transcript, type TranscriptionJob, type TypographyPage,
} from "@/lib/typography"

const control = "min-w-0 rounded-md border bg-background px-2 py-1.5 text-sm"
const stages = {
  checking_cache: "Checking for a saved transcript…",
  extracting_audio: "Extracting audio…",
  transcribing: "Loading the model and transcribing locally…",
}
const message = (error: unknown) => error instanceof Error ? error.message : "The typography request failed."

function PresetSelect() {
  return (
    <label className="grid gap-1 text-xs">Caption style
      <select name="preset" className={control}>
        {presets.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
  )
}

function PageControls({ offset, next, change }: { offset: number; next: number | null; change: (value: number) => void }) {
  return (
    <div className="flex gap-2">
      <Button type="button" variant="secondary" disabled={offset === 0} onClick={() => change(Math.max(0, offset - 25))}>Previous</Button>
      <Button type="button" variant="secondary" disabled={next === null} onClick={() => { if (next !== null) change(next) }}>Next</Button>
    </div>
  )
}

function TextEditor({
  element, busy, save, remove, apply,
}: {
  element?: TextElement
  busy: boolean
  save: (form: FormData) => void
  remove: () => void
  apply: (form: FormData) => void
}) {
  const style = element?.style ?? defaultStyle
  return (
    <div className="space-y-3">
      <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); save(new FormData(event.currentTarget)) }}>
        <label className="grid gap-1 text-xs">Text
          <textarea name="text" required maxLength={2000} className={control} defaultValue={element?.text} />
        </label>
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="grid gap-1 text-xs">{element?.asset_id ? "Source" : "Timeline"} start (s)
            <input name="start" inputMode="decimal" className={control} required defaultValue={seconds(element?.start_us ?? 0)} />
          </label>
          <label className="grid gap-1 text-xs">{element?.asset_id ? "Source" : "Timeline"} end (s)
            <input name="end" inputMode="decimal" className={control} required defaultValue={seconds(element?.end_us ?? 1_000_000)} />
          </label>
        </div>
        <details className="rounded border p-2">
          <summary className="cursor-pointer text-xs font-medium">Text styling</summary>
          <div className="mt-2 grid gap-2 sm:grid-cols-3">
            <label className="grid gap-1 text-xs">Font family<input name="font" className={control} maxLength={80} required defaultValue={style.font_family} /></label>
            <label className="grid gap-1 text-xs">Font size<input name="size" className={control} type="number" min={8} max={180} required defaultValue={style.font_size} /></label>
            <label className="grid gap-1 text-xs">Weight
              <select name="weight" className={control} defaultValue={style.font_weight}><option value="normal">Normal</option><option value="bold">Bold</option></select>
            </label>
            <label className="grid gap-1 text-xs">Text colour<input name="colour" className={control} type="color" defaultValue={style.colour} /></label>
            <label className="grid gap-1 text-xs">Background colour<input name="background" className={control} type="color" defaultValue={style.background ?? "#202038"} /></label>
            <label className="flex items-center gap-2 text-xs"><input name="box" type="checkbox" defaultChecked={style.background !== null} />Show background</label>
            <label className="grid gap-1 text-xs">Horizontal position (%)<input name="x" className={control} type="number" min={0} max={100} required defaultValue={style.x} /></label>
            <label className="grid gap-1 text-xs">Vertical position (%)<input name="y" className={control} type="number" min={0} max={100} required defaultValue={style.y} /></label>
            <label className="grid gap-1 text-xs">Alignment
              <select name="alignment" className={control} defaultValue={style.alignment}>
                <option value="left">Left</option><option value="center">Center</option><option value="right">Right</option>
              </select>
            </label>
            <label className="grid gap-1 text-xs">Outline<input name="outline" className={control} type="number" min={0} max={12} required defaultValue={style.outline} /></label>
            <label className="grid gap-1 text-xs">Shadow<input name="shadow" className={control} type="number" min={0} max={12} required defaultValue={style.shadow} /></label>
            <label className="grid gap-1 text-xs">Opacity (%)<input name="opacity" className={control} type="number" min={0} max={100} required defaultValue={style.opacity} /></label>
          </div>
        </details>
        <div className="flex flex-wrap gap-2">
          <Button disabled={busy}>{element ? "Save text" : "Add text"}</Button>
          {element && <Button type="button" variant="secondary" disabled={busy} onClick={remove}>Delete text</Button>}
        </div>
      </form>
      {element && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); apply(new FormData(event.currentTarget)) }}>
          <PresetSelect />
          <label className="grid gap-1 text-xs">Highlight keywords (comma separated)
            <input name="keywords" className={control} placeholder="Optional" />
          </label>
          <Button variant="secondary" disabled={busy}>Apply caption style</Button>
        </form>
      )}
    </div>
  )
}

function markedText(cue: TypographyPage["active"][number], time: number): ReactNode {
  if (cue.style.effect === "none") return cue.text
  const marked: ReactNode[] = []
  const normalize = (word: string) => word.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "")
  const keywords = new Set(cue.style.keywords.map(normalize))
  let cursor = 0
  for (const word of cue.words) {
    const start = cue.text.indexOf(word.text, cursor)
    if (start < 0) continue
    const end = start + word.text.length
    marked.push(cue.text.slice(cursor, start))
    const selected = (!keywords.size || keywords.has(normalize(word.text))) &&
      word.start_us <= time && (cue.style.effect === "karaoke" || time < word.end_us)
    marked.push(<span key={start} style={selected ? { color: cue.style.accent } : undefined}>{word.text}</span>)
    cursor = end
  }
  marked.push(cue.text.slice(cursor))
  return marked
}

export default function TypographyEditor({
  project, span, revision, onEdited, initialSelection,
}: { project: Project; span: number; revision?: number; onEdited: () => void; initialSelection?: string }) {
  const id = project.id
  const [models, setModels] = useState<ModelSizes | null>(null)
  const [model, setModel] = useState<keyof ModelSizes>("tiny")
  const [allowDownload, setAllowDownload] = useState(false)
  const [job, setJob] = useState<TranscriptionJob | null>(null)
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [transcriptOffset, setTranscriptOffset] = useState(0)
  const [view, setView] = useState<TypographyPage | null>(null)
  const [offset, setOffset] = useState(0)
  const [preview, setPreview] = useState(0)
  const [selected, setSelected] = useState(initialSelection ?? "")
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const time = Math.min(preview, span)
  const transcriptId = job?.transcript_id

  useEffect(() => {
    const controller = new AbortController()
    const showError = (error: unknown) => { if (!controller.signal.aborted) setError(message(error)) }
    void modelSizes(controller.signal).then(setModels, showError)
    void getTranscription(id, undefined, controller.signal).then(
      (latest) => { if (!controller.signal.aborted) setJob((current) => current ?? latest) },
      (error: unknown) => {
        if (!(error instanceof ProjectRequestError && error.status === 404)) showError(error)
      },
    )
    return () => controller.abort()
  }, [id])

  useEffect(() => {
    if (!job || (job.status !== "queued" && job.status !== "running")) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void getTranscription(id, job.id, controller.signal).then(
        (next) => { if (!controller.signal.aborted) setJob(next) },
        (error: unknown) => {
          if (controller.signal.aborted) return
          setError(message(error))
          if (error instanceof ProjectRequestError && error.status === 404) setJob(null)
          else setJob((current) => current ? { ...current } : current)
        },
      )
    }, 800)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [id, job])

  useEffect(() => {
    if (!transcriptId) return
    const controller = new AbortController()
    void getTranscript(id, transcriptId, transcriptOffset, controller.signal).then(
      (page) => { if (!controller.signal.aborted) setTranscript(page) },
      (error: unknown) => { if (!controller.signal.aborted) setError(message(error)) },
    )
    return () => controller.abort()
  }, [id, transcriptId, transcriptOffset])

  useEffect(() => {
    if (revision === undefined) return
    const controller = new AbortController()
    void loadTypography(id, offset, time, controller.signal).then(
      (page) => { if (!controller.signal.aborted) setView((current) => !current || page.revision >= current.revision ? page : current) },
      (error: unknown) => { if (!controller.signal.aborted) setError(message(error)) },
    )
    return () => controller.abort()
  }, [id, offset, time, revision, refresh])

  const element = view?.elements.find((item) => item.id === selected)
  const activeJob = job?.status === "queued" || job?.status === "running"
  const audioAssets = project.assets.filter((asset) => asset.has_audio)

  async function perform(action: () => Promise<void>) {
    setError("")
    setBusy(true)
    try {
      await action()
    } catch (error) {
      setError(message(error))
      if (error instanceof ProjectRequestError && error.status === 409) {
        setRefresh((value) => value + 1)
      }
    } finally {
      setBusy(false)
    }
  }

  function handleTranscribe(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    void perform(async () => {
      const started = await startTranscription(id, {
        asset_id: fields.get("asset"), model, language: String(fields.get("language") || "").toLowerCase() || null,
        device: fields.get("device"), allow_download: allowDownload,
      })
      setTranscript(null)
      setTranscriptOffset(0)
      setJob(started)
      setAllowDownload(false)
    })
  }

  function editTimeline(action: (current: number) => Promise<{ revision: number; element_id: string | null }>) {
    if (!view) return
    void perform(async () => {
      const result = await action(view.revision)
      if (result.element_id) setSelected(result.element_id)
      setView((current) => current && current.revision <= result.revision ? { ...current, revision: result.revision } : current)
      setRefresh((value) => value + 1)
      onEdited()
    })
  }

  function save(fields: FormData) {
    editTimeline((current) => {
      const style: TextStyle = {
        ...(element?.style ?? defaultStyle),
        font_family: String(fields.get("font")),
        font_size: Number(fields.get("size")),
        font_weight: fields.get("weight") as TextStyle["font_weight"],
        colour: String(fields.get("colour")),
        background: fields.has("box") ? String(fields.get("background")) : null,
        x: Number(fields.get("x")), y: Number(fields.get("y")),
        alignment: fields.get("alignment") as TextStyle["alignment"],
        outline: Number(fields.get("outline")), shadow: Number(fields.get("shadow")), opacity: Number(fields.get("opacity")),
      }
      return saveText(id, element?.id, {
        revision: current, text: fields.get("text"), start_us: timestamp(fields, "start"), end_us: timestamp(fields, "end"), style,
      })
    })
  }

  return (
    <div className="space-y-5">
      <section aria-label="Transcription" className="space-y-3 rounded-lg border p-3">
        <h5 className="text-sm font-semibold">Transcription</h5>
        {audioAssets.length === 0 ? <p className="text-sm text-muted-foreground">Import media with audio to transcribe it.</p> : (
          <form onSubmit={handleTranscribe} className="grid gap-2 sm:grid-cols-2">
            <label className="grid gap-1 text-xs">Media to transcribe
              <select name="asset" required className={control}>
                {audioAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-xs">Transcription model
              <select value={model} className={control} onChange={(event) => {
                setModel(event.target.value as keyof ModelSizes); setAllowDownload(false)
              }}>
                {(["tiny", "base", "small"] as const).map((name) => <option key={name} value={name}>{name}{models ? " · ~" + models[name] + " MB" : ""}</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-xs">Language code
              <input name="language" maxLength={3} pattern="[A-Za-z]{2,3}" className={control} placeholder="Auto-detect" />
            </label>
            <label className="grid gap-1 text-xs">Device
              <select name="device" className={control}><option value="cpu">CPU (INT8)</option><option value="cuda">NVIDIA CUDA</option></select>
            </label>
            {models && (
              <label className="flex items-start gap-2 text-sm sm:col-span-2">
                <input type="checkbox" checked={allowDownload} onChange={(event) => setAllowDownload(event.target.checked)} />
                Allow the {model} model download if needed (about {models[model]} MB).
              </label>
            )}
            <Button disabled={busy || activeJob || !models}>Transcribe</Button>
          </form>
        )}
        {job && <p role="status" className="text-sm text-muted-foreground">
          {job.status === "succeeded" ? job.cached ? "Saved transcript loaded." : "Transcript ready." :
            job.status === "failed" ? job.error : job.stage ? stages[job.stage] : "Transcription queued…"}
        </p>}
        {transcript && (
          <div className="space-y-2">
            <h6 className="text-sm font-medium">Transcript · {transcript.language}</h6>
            {transcript.segments.length === 0 && <p className="text-sm text-muted-foreground">No speech segments.</p>}
            {transcript.segments.map((segment) => (
              <form key={segment.id + ":" + transcript.revision} className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
                event.preventDefault()
                const fields = new FormData(event.currentTarget)
                void perform(async () => setTranscript(await correctTranscript(id, transcript, transcriptOffset, segment.id, String(fields.get("segment")))))
              }}>
                <label className="grid min-w-44 flex-1 gap-1 text-xs">Transcript at {seconds(segment.start_us)} s
                  <textarea name="segment" defaultValue={segment.text} maxLength={2000} rows={2} required className={control} />
                </label>
                <Button variant="secondary" disabled={busy}>Save correction</Button>
              </form>
            ))}
            {(transcriptOffset > 0 || transcript.next_offset !== null) &&
              <PageControls offset={transcriptOffset} next={transcript.next_offset} change={setTranscriptOffset} />}
            <form className="flex flex-wrap items-end gap-2 pt-2" onSubmit={(event) => {
              event.preventDefault()
              const fields = new FormData(event.currentTarget)
              editTimeline((current) => generateCaptions(id, {
                revision: current, transcript_id: transcript.id, transcript_revision: transcript.revision,
                preset: fields.get("preset"), replace: fields.has("replace"),
              }))
            }}>
              <PresetSelect />
              <label className="flex items-center gap-2 text-xs"><input type="checkbox" name="replace" />Replace captions for this media</label>
              <Button disabled={busy || !view || transcript.segments.length === 0}>Generate captions</Button>
            </form>
          </div>
        )}
      </section>

      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}

      {view && (
        <section aria-label="Caption track" className="space-y-3 rounded-lg border p-3">
          <h5 className="text-sm font-semibold">Caption track</h5>
          <div className="relative h-8 rounded border bg-background">
            {view.spans.map((cue) => (
              <button
                key={cue.element_id + ":" + cue.clip_id}
                type="button" aria-pressed={selected === cue.element_id}
                aria-label={"Caption at " + seconds(cue.start_us) + " seconds"}
                className="absolute inset-y-1 min-w-1 truncate rounded-sm bg-primary px-1 text-xs text-primary-foreground aria-pressed:ring-2 aria-pressed:ring-foreground"
                style={{ left: Math.min(100, 100 * cue.start_us / Math.max(span, 1)) + "%",
                  width: Math.min(100, 100 * (cue.end_us - cue.start_us) / Math.max(span, 1)) + "%" }}
                onClick={() => { setSelected(cue.element_id); setPreview(cue.start_us) }}
              >{view.elements.find((item) => item.id === cue.element_id)?.text}</button>
            ))}
          </div>
          <label className="grid gap-1 text-xs">Caption preview at {seconds(time)} s
            <input type="range" aria-label="Caption preview time" value={time} max={Math.max(span, 1)} step={1}
              disabled={span === 0} onChange={(event) => setPreview(Number(event.target.value))} />
          </label>
          <div aria-label="Caption preview" className="relative mx-auto w-full max-w-md overflow-hidden rounded bg-black"
            style={{ aspectRatio: project.settings.resolution.width / project.settings.resolution.height, containerType: "size" }}>
            {view.active.map((cue) => (
              <div key={cue.element_id + ":" + cue.clip_id} className="absolute max-w-full whitespace-pre-wrap"
                style={{
                  left: cue.style.x + "%", top: cue.style.y + "%",
                  transform: "translate(" + ({ left: "0", center: "-50%", right: "-100%" }[cue.style.alignment]) + ", -100%)",
                  textAlign: cue.style.alignment, fontFamily: cue.style.font_family + ", sans-serif", fontWeight: cue.style.font_weight,
                  fontSize: cue.style.font_size / 7.2 + "cqh", color: cue.style.colour, backgroundColor: cue.style.background ?? undefined,
                  opacity: cue.style.opacity / 100, WebkitTextStroke: cue.style.outline / 14.4 + "cqh black",
                  paintOrder: "stroke fill", textShadow: cue.style.shadow ? "0.08em 0.08em 0 black" : undefined,
                }}>{markedText(cue, time)}</div>
            ))}
          </div>
          {view.elements.length > 0 && (
            <label className="grid gap-1 text-xs">Text element
              <select className={control} value={element?.id ?? ""} onChange={(event) => setSelected(event.target.value)}>
                <option value="">New text</option>
                {view.elements.map((item) => <option key={item.id} value={item.id}>{item.text.slice(0, 70)}</option>)}
              </select>
            </label>
          )}
          {(offset > 0 || view.next_offset !== null) && <PageControls offset={offset} next={view.next_offset} change={setOffset} />}
          <TextEditor key={(element?.id ?? "new") + ":" + view.revision} busy={busy} element={element} save={save} remove={() => {
            if (element) editTimeline((current) => deleteText(id, element.id, current))
          }} apply={(fields) => {
            if (element) editTimeline((current) => styleText(id, element.id, {
              revision: current, preset: fields.get("preset"),
              keywords: String(fields.get("keywords") || "").split(",").map((word) => word.trim()).filter(Boolean),
            }))
          }} />
        </section>
      )}
    </div>
  )
}
