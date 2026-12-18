import { useEffect, useRef, useState } from "react"
import { ArrowUpFromLine, Download, Film, Scissors } from "lucide-react"
import { Button } from "@/components/ui/button"
import { listProjects, loadProject, type Project, type ProjectSummary } from "@/lib/projects"
import { describe, exportShort, generateShorts, buildDrafts, withShort, type Pool, type Draft, type Progress, type RankingMode, type Source } from "@/lib/shorts"

import TemplateGallery from "@/TemplateGallery"
import ShortMetadata from "@/ShortMetadata"
import ShortEdit from "@/ShortEdit"
import ShortPlayer from "@/ShortPlayer"
import { clippingSend, type Layout, type Variant, type Short, type StyleEntry } from "@/lib/clipping"

const formats = [
  { format: "vertical", label: "Export Vertical", detail: "720 × 1280" },
  { format: "horizontal", label: "Export Horizontal", detail: "1280 × 720" },
  { format: "original", label: "Original quality", detail: "Source size" },
] as const

type Format = typeof formats[number]["format"]
function exportKey(short: Short, format: Format) {
  return `${short.project_id}-${short.revision}-${format}-${format === "original" ? "" : JSON.stringify(short.layouts?.[format])}`
}

function timestamp(time: number) {
  const seconds = Math.round(time / 1000) / 1000
  const minutes = Math.floor(seconds / 60)
  return [Math.floor(minutes / 60), minutes % 60, Math.floor(seconds % 60)]
    .map(n => String(n).padStart(2, "0")).join(":") + seconds.toFixed(3).slice(-4).replace(/\.?0+$/, "")
}

function ExistingVideo({ choose }: { choose: (source: Source) => void }) {
  const [projects, setProjects] = useState<ProjectSummary[]>()
  const [project, setProject] = useState<Project>()
  const [error, setError] = useState("")
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])

  async function load(id?: string) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setError("")
    setProject(undefined)
    try {
      if (id) setProject(await loadProject(id, controller.signal))
      else setProjects(await listProjects(controller.signal))
    } catch (error) {
      if (!controller.signal.aborted) setError(describe(error))
    }
  }

  const videos = project?.assets.filter(asset => asset.kind === "video")
  return <details className="existing-video" onToggle={e => { if (e.currentTarget.open) void load() }}>
    <summary>Use a video from a project</summary>
    {error && <p role="alert">{error}</p>}
    {projects?.length === 0 && <p>Import a video above to start your first project.</p>}
    {!!projects?.length && <select aria-label="Source project" value={project?.id ?? ""} onChange={e => void load(e.target.value)}>
      <option value="">Select a project</option>
      {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>}
    {project && videos?.map(asset => <Button key={asset.id} variant="outline" onClick={() => choose({ project: project.id, asset })}>
      <Film size={15}/><span className="truncate">{asset.filename}</span>
    </Button>)}
    {videos?.length === 0 && <p>This project has no videos.</p>}
  </details>
}

export default function GenerateShorts() {
  const input = useRef<HTMLInputElement>(null)
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  const [dragging, setDragging] = useState(false)
  const [mode, setMode] = useState<RankingMode>("auto")
  const [source, setSource] = useState<Source>()
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [summary, setSummary] = useState("")
  const [index, select] = useState(0)
  const [saving, setSaving] = useState(false)
  const [styles, setStyles] = useState<StyleEntry[]>([])
  const [template, setTemplate] = useState("")
  const [camera, setCamera] = useState("")
  async function browseStyles() {
    try {
      const response = await fetch("/api/clipping/styles")
      if (!response.ok) throw new Error("Could not load templates.")
      setStyles(await response.json())
    } catch(error) { setError(describe(error)) }
  }
  const [target, setTarget] = useState(10)
  const [pool, setPool] = useState<Pool>()
  const [editing, setEditing] = useState(false)
  const [checked, setChecked] = useState<string[]>([])
  const approved = drafts.filter(d => d.short.review === "approved").map(d => d.short.project_id)
  const exportPanel = useRef<HTMLFieldSetElement>(null)
  const selected = drafts[index]
  const short = selected?.short
  const id = short?.project_id
  const candidate = selected?.candidate
  const duration = short?.duration_us ? short.duration_us / 1e6 : candidate ? (candidate.end_us - candidate.start_us) / 1e6 : 0
  const alternatives = pool?.alternatives.filter(c => !drafts.some((d,i) => i !== index && d.candidate.start_us < c.end_us && c.start_us < d.candidate.end_us)) ?? []
  const resolution = source?.asset?.resolution
  const [progress, setProgress] = useState<{stage: string; percent?: number}>()
  const [error, setError] = useState("")
  const [exports, setExports] = useState<Record<string, {batch:string; url:string}>>({})
  const [exporting, setExporting] = useState(false)
  const [cancelled, setCancelled] = useState(false)
  const busy = !!progress || saving

  async function run(kind: "generate" | "export", work: (signal: AbortSignal, report: Progress) => Promise<void>) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    setExporting(kind === "export")
    setError("")
    setCancelled(false)
    try {
      await work(controller.signal, (stage, percent) => setProgress(controller.signal.aborted ? {stage: "Cancelling…"} : { stage, percent }))
    } catch (error) {
      if (controller.signal.aborted && (error === controller.signal.reason || (error instanceof Error && error.name === "AbortError"))) setCancelled(true)
      else setError(describe(error))
    } finally {
      setProgress(undefined)
      active.current = null
    }
  }

  function generate(next: Source, selected = mode) {
    setMode(selected)
    setSource(next)
    select(0)
    setChecked([])
    setEditing(false)
    setDrafts([])
    setSummary("")
    setExports({})
    void run("generate", (signal, report) => generateShorts(next, selected, signal, report, (results, message, pool) => {
      setPool(pool)
      setDrafts(results)
      setSummary(message)
    }, setSource, target, {template:styles.find(s=>s.id===template), camera}))
  }
  async function update(path:string, body:object) {
    setSaving(true)
    setError("")
    try {
      const saved = await clippingSend<Short>(source!.project!, `/shorts/${id}/${path}`, {revision:short.revision, ...body}, "PUT")
      setDrafts(current => current.map(d => d.short.project_id === id ? withShort(d.candidate, saved) : d))
      if (saved.review === "rejected") setChecked(ids => ids.filter(key => key !== id))
      if (path === "edit") setEditing(false)
      return true
    } catch (error) {
      setError(describe(error))
      return false
    } finally {
      setSaving(false)
    }
  }

  function save(format: Variant, layout: Layout) {
    void update("layouts/" + format, {layout})
  }

  async function swap(value:string) {
    if (!value || !pool) return
    setSaving(true)
    setError("")
    setEditing(false)
    try {
      const next = [...drafts]
      const alternate = pool.alternatives.find(item => item.id === value)
      if (alternate) {
        const result = await buildDrafts(source!.project!, pool, [alternate])
        if (!result.drafts.length) throw new Error(result.failures.join(" "))
        next[index] = result.drafts[0]
        setChecked(ids => ids.filter(key => key !== id))
        setPool({...pool, alternatives:[candidate,...pool.alternatives.filter(c => c.id !== value)]})
      } else {
        const other = next.findIndex(d => d.candidate.id === value)
        if (other < 0) return
        next[index] = next[other]
        next[other] = selected
      }
      setDrafts(next)
    } catch(error) {
      setError(describe(error))
    } finally {
      setSaving(false)
    }
  }

  function renderExports(ids:string[], outputs: Format[]) {
    void run("export", async (signal, report) => {
      for (const [i, draft] of drafts.entries()) {
        if (!ids.includes(draft.short.project_id)) continue
        for (const format of outputs) {
          const key = exportKey(draft.short,format)
          if (exports[key]) continue
          const prefix = `Short ${i+1} · ${format}`
          report(prefix + " · Queuing export")
          const output = await exportShort(source!.project!, draft.short, format, `Reelio-${i+1}-${format}`, signal,
            (stage, percent) => report(`${prefix} · ${stage}`, percent)).catch(error => {
              signal.throwIfAborted()
              throw new Error(`${prefix} export failed. ${describe(error)} Choose the same export again to resume. Completed files will be reused.`)
            })
          setExports(current => ({...current,[key]:output}))
        }
      }
    })
  }

  function choose(files: FileList | null) {
    const file = files?.[0]
    if (!file || files.length !== 1 || !file.size || !(file.type.startsWith("video/") || /\.(mp4|m4v|mov|mkv|webm)$/i.test(file.name))) {
      setError("Choose one non-empty video file, such as MP4, MOV or WebM.")
      return
    }
    generate({ file })
  }

  if (!source) return <section className="hero">
    <p className="hero-kicker"><Scissors size={15}/> Local video editing</p>
    <h1>Find the moments<br/><em>worth posting.</em></h1>
    <p className="hero-copy">Turn one video into up to {target} distinct, editable Shorts in 9:16 and 16:9. Preview each pick and export the ones you like.</p>
    <div className="shorts-drop" data-dragging={dragging}
      onDragOver={e => { e.preventDefault(); setDragging(true) }}
      onDragLeave={e => { if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) setDragging(false) }}
      onDrop={e => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files) }}>
      <fieldset className="shorts-mode">
        <legend className="sr-only">Highlight ranking</legend>
        <label><input type="radio" name="ranking" checked={mode === "auto"} onChange={() => setMode("auto")}/>Auto</label>
        <label><input type="radio" name="ranking" checked={mode === "visual_first"} onChange={() => setMode("visual_first")}/>Visual-first</label>
        <label><input type="radio" name="ranking" checked={mode === "voice_reactions"} onChange={() => setMode("voice_reactions")}/>Voice reactions</label>
      </fieldset>
      <div className="shorts-mode-hint">{mode === "auto" ? "Action, dialogue and voice reactions, especially when they coincide" : mode === "visual_first" ? "Prioritize reveals, reactions and action in anime or gameplay" : "Focus on changes in voice level and pitch"}</div>
      <label className="short-count">Target Shorts <select value={target} onChange={e => setTarget(Number(e.target.value))}>
        {Array.from({length:15}, (_, i) => <option key={i}>{i+1}</option>)}
      </select></label>
      <div className="short-treatment">
        <label>Vertical camera <select value={camera} onChange={e => setCamera(e.target.value)}>
          <option value="">Template default</option><option value="action">Follow action by shot</option>
          <option value="face">Track speaker · OpenCV</option><option value="center">Center</option><option value="fit">Fit</option>
        </select></label>
        {styles.length ? <>
          <label>Template <select value={template} onChange={e=>setTemplate(e.target.value)}>
            <option value="">Continuous · minimal captions</option>
            {styles.map(s => <option key={s.id} value={s.id}>{s.style.name}</option>)}
          </select></label>
          <TemplateGallery styles={styles} selected={template} onSelect={setTemplate}/>
        </> : <Button variant="outline" size="sm" onClick={browseStyles}>Browse templates</Button>}
      </div>
      <input ref={input} type="file" hidden aria-label="Local video" accept="video/*,.mkv,.mov,.webm,.mp4"
        onChange={e => { choose(e.target.files); e.target.value = "" }} />
      <Button size="lg" onClick={() => input.current?.click()}><ArrowUpFromLine size={18}/>Generate Shorts</Button>
      <p>{dragging ? "Drop to start" : "Choose a video or drop it here"}</p>
      <small>Runs on this computer. No account required.</small>
      {error && <p role="alert">{error}</p>}
    </div>
    <ExistingVideo choose={generate}/>
  </section>

  return <section className="shorts-workspace" aria-label="Generate Shorts">
    <div className="shorts-heading">
      <div><h1>{drafts.length ? "Your Shorts" : "Generate Shorts"}</h1>
        <p>{source.file?.name ?? source.asset?.filename} · {mode === "auto" ? "Auto" : mode === "visual_first" ? "Visual-first" : "Voice reactions"}</p>
        {drafts.length > 0 && <strong aria-live="polite">Short {index + 1} of {drafts.length}</strong>}
      </div>
      {!busy && <div className="shorts-actions">
        {source.asset && <Button variant="secondary" onClick={() => generate(source, mode === "auto" ? "voice_reactions" : "auto")}>
          {mode === "auto" ? "Find voice reactions" : "Run Auto"}
        </Button>}
        {source.asset && mode !== "visual_first" && <Button variant="secondary" onClick={() => generate(source, "visual_first")}>Run Visual-first</Button>}
        {source.project && <Button variant="outline" asChild><a href={`#editor/${source.project}/manual`}>Open source project</a></Button>}
        <Button variant="secondary" onClick={() => { setSource(undefined); setError(""); setCancelled(false) }}>Choose another video</Button>
      </div>}
    </div>
    {summary && <p>{summary}</p>}
    {progress && <div className="shorts-progress">
      <div role="status">{progress.stage}{progress.percent != null && ` · ${progress.percent}%`}</div>
      <progress max={100} value={progress.percent} aria-label={progress.stage}/>
      <Button variant="outline" size="sm" disabled={progress.stage === "Cancelling…"} onClick={() => { active.current?.abort(); setProgress({stage: "Cancelling…"}) }}>Cancel</Button>
    </div>}
    {cancelled && <p role="status">{exporting ? "Export cancelled. Choose a format to try again." : "Generation cancelled. You can resume with the same video."}</p>}
    {error && <p role="alert">{error}</p>}
    {!busy && !exporting && !drafts.length && (error || cancelled) &&
      <Button onClick={() => generate(source)}>{cancelled ? "Resume generation" : "Retry generation"}</Button>}
    {!!drafts.length && <div className="shorts-actions short-review">
      <strong>{approved.length} approved</strong>
      <Button size="sm" variant="outline" disabled={busy || !approved.length} onClick={() => setChecked(approved)}>Select approved</Button>
      {!!checked.length && <Button size="sm" variant="ghost" disabled={busy} onClick={() => setChecked([])}>Clear selection</Button>}
    </div>}
    {!!checked.length && <div className="shorts-actions">
      <strong>{checked.length} selected</strong>
      {(["vertical","horizontal","both"] as const).map(format => <Button key={format} size="sm" disabled={busy}
        onClick={() => renderExports(checked, format === "both" ? ["vertical","horizontal"] : [format])}>Export selected · {format}</Button>)}
      {drafts.map(({short}, i) => checked.includes(short.project_id) && formats.slice(0,2).map(({format}) => {
        const url = exports[exportKey(short, format)]?.url
        return url && <a key={url} download={`Reelio-${i+1}-${format}.mp4`} href={url}>↓ Short {i+1} · {format}</a>
      }))}
    </div>}
    {selected && <div className="shorts-grid">
      <nav className="short-list" aria-label="Generated shorts">{drafts.map(({short, candidate}, i) =>
        <div key={short.project_id}>
        <input type="checkbox" aria-label={`Select short ${i+1}`} disabled={busy || short.review === "rejected"} checked={checked.includes(short.project_id)}
          onChange={e => setChecked(e.target.checked ? [...checked, short.project_id] : checked.filter(key => key !== short.project_id))}/>
        <button aria-label={`Short ${i + 1}`} aria-pressed={index === i} disabled={saving} onClick={() => {select(i); setEditing(false)}}>
          <img alt="" loading="lazy" src={`/api/projects/${source.project}/assets/${candidate.asset_id}/thumbnail?at_us=${candidate.moment_us ?? Math.floor((candidate.start_us + candidate.end_us) / 2)}`}/>
          <span>Short {i + 1}<small>{timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</small>{candidate.lower_confidence && <small>Lower confidence</small>}</span>
        {short.review && short.review !== "pending" && <small>{short.review}</small>}
        </button></div>)}</nav>
      <article key={id}>
          <div className="shorts-actions short-toolbar">
            <h2>Short {index + 1} · {+duration.toFixed(3)} s</h2>
            <Button variant="outline" size="sm" disabled={busy} onClick={() => setEditing(!editing)}>{editing ? "Close edit" : "Edit"}</Button>
            <Button size="sm" disabled={busy} onClick={() => update("review",{review:"approved"})}>{short.review === "approved" ? "Approved" : "Approve"}</Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => update("review",{review:"rejected"})}>{short.review === "rejected" ? "Rejected" : "Reject"}</Button>
            <Button size="sm" variant="secondary" onClick={() => exportPanel.current?.scrollIntoView({block:"center"})}>Export</Button>
            {(drafts.length>1 || !!alternatives.length) && <select aria-label="Swap candidate" disabled={busy} value="" onChange={e => swap(e.target.value)}>
              <option value="">Swap candidate</option>
              {alternatives.map(c => <option key={c.id} value={c.id}>Alternate · {timestamp(c.start_us)} – {timestamp(c.end_us)}</option>)}
              {drafts.map((d,i) => i!==index && <option key={d.candidate.id} value={d.candidate.id}>Swap with short {i+1}</option>)}
            </select>}
          </div>
          {editing && <ShortEdit draft={selected} disabled={busy} save={body => update("edit",body)}/>}
          <ShortPlayer key={short.revision} project={source.project!} short={short} duration={duration} save={save} thumbnail={thumbnail_us => update("thumbnail",{thumbnail_us})}
            disabled={busy} aspect={resolution ? resolution.width / resolution.height : 16 / 9}/>
          <p className="short-range">Source {timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</p>
          <p className="short-reason">{candidate.explanations[0]}</p>
          {candidate.explanations.length > 1 && <details className="short-evidence">
            <summary>More evidence</summary>
            <ul>{candidate.explanations.slice(1).map(reason => <li key={reason}>{reason}</li>)}</ul>
          </details>}
          {!candidate.excerpt && <small>Captions unavailable · No timed dialogue for this pick</small>}
          <div className="shorts-actions">
            <Button variant="outline" size="sm" asChild><a href={`#editor/${id}/manual`} target="_blank" rel="noopener">Open timeline</a></Button>
          </div>
          <fieldset ref={exportPanel} className="short-exports">
            <legend>Export MP4</legend>
            {formats.map(({ format, label, detail }) => {
              const key = exportKey(short,format)
              const name = `Reelio-${index + 1}-${format}`
              const size = format === "original" && source.asset?.resolution
                ? `${source.asset.resolution.width} × ${source.asset.resolution.height}` : detail
              return <div key={format}>
                {exports[key] ? <Button size="sm" variant="secondary" asChild>
                  <a href={exports[key].url} download={`${name}.mp4`} aria-label={`Download ${label.replace("Export ", "")}`}><Download size={15}/>{label.replace("Export ", "")}</a>
                </Button> : <Button size="sm" disabled={busy} onClick={() => renderExports([id],[format])}>{label}</Button>}
                <small>{exports[key] ? "Download" : format === "original" ? "Full frame" : format === "vertical" ? "9:16" : "16:9"} · {size}</small>
              </div>
            })}
          </fieldset>
          {short.review === "approved" && <ShortMetadata project={source.project!} short={short} disabled={busy}
            save={body=>update("metadata",body)} uploading={setSaving} outputs={formats.flatMap(({format}) => {
              const output = exports[exportKey(short,format)]
              return output ? [{format,batch:output.batch}] : []
            })}/>}
        </article>
    </div>}
  </section>
}
