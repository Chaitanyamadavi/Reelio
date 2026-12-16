import { useEffect, useRef, useState } from "react"
import { ArrowUpFromLine, Download, Film, Scissors } from "lucide-react"
import { Button } from "@/components/ui/button"
import { listProjects, loadProject, type Project, type ProjectSummary } from "@/lib/projects"
import { describe, exportShort, generateShorts, type Draft, type Progress, type RankingMode, type Source } from "@/lib/shorts"

const formats = [
  { format: "original", label: "Original quality", detail: "Source size" },
  { format: "vertical", label: "Vertical Short", detail: "720 × 1280" },
] as const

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
  const [progress, setProgress] = useState<{stage: string; percent?: number}>()
  const [error, setError] = useState("")
  const [exports, setExports] = useState<Record<string, string>>({})
  const [exporting, setExporting] = useState(false)
  const [cancelled, setCancelled] = useState(false)
  const busy = !!progress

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
    setDrafts([])
    setExports({})
    void run("generate", (signal, report) => generateShorts(next, selected, signal, report, setDrafts, setSource))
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
    <p className="hero-copy">Turn one long video into up to three editable 9:16 Shorts. Preview each pick and export the ones you like.</p>
    <div className="shorts-drop" data-dragging={dragging}
      onDragOver={e => { e.preventDefault(); setDragging(true) }}
      onDragLeave={e => { if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) setDragging(false) }}
      onDrop={e => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files) }}>
      <fieldset className="shorts-mode">
        <legend className="sr-only">Highlight ranking</legend>
        <label><input type="radio" name="ranking" checked={mode === "auto"} onChange={() => setMode("auto")}/>Auto</label>
        <label><input type="radio" name="ranking" checked={mode === "voice_reactions"} onChange={() => setMode("voice_reactions")}/>Voice reactions</label>
      </fieldset>
      <div className="shorts-mode-hint">{mode === "auto" ? "Action, dialogue and strong vocal changes" : "Focus on changes in voice level and pitch"}</div>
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
        <p>{source.file?.name ?? source.asset?.filename} · {mode === "auto" ? "Auto" : "Voice reactions"}</p></div>
      {!busy && <div className="shorts-actions">
        {source.asset && <Button variant="secondary" onClick={() => generate(source, mode === "auto" ? "voice_reactions" : "auto")}>
          {mode === "auto" ? "Find voice reactions" : "Run Auto"}
        </Button>}
        {source.project && <Button variant="outline" asChild><a href={`#editor/${source.project}/manual`}>Open source project</a></Button>}
        <Button variant="secondary" onClick={() => { setSource(undefined); setError(""); setCancelled(false) }}>Choose another video</Button>
      </div>}
    </div>
    {progress && <div className="shorts-progress">
      <div role="status">{progress.stage}{progress.percent != null && ` · ${progress.percent}%`}</div>
      <progress max={100} value={progress.percent} aria-label={progress.stage}/>
      <Button variant="outline" size="sm" disabled={progress.stage === "Cancelling…"} onClick={() => { active.current?.abort(); setProgress({stage: "Cancelling…"}) }}>Cancel</Button>
    </div>}
    {cancelled && <p role="status">{exporting ? "Export cancelled. Choose a format to try again." : "Generation cancelled. You can resume with the same video."}</p>}
    {error && <p role="alert">{error}</p>}
    {!busy && ((!exporting && (error || cancelled)) || drafts.some(d => !d.preview)) &&
      <Button onClick={() => generate(source)}>{cancelled ? "Resume generation" : "Retry generation"}</Button>}
    {drafts.length > 0 && <div className="shorts-grid">
      {drafts.map(({ short, candidate, preview, error }, index) => {
        const id = short.project_id
        const duration = (candidate.end_us - candidate.start_us) / 1e6
        return <article key={id}>
          {preview ? <video aria-label={`Short ${index + 1} preview`} src={preview} controls playsInline preload="metadata"
            onError={() => setError("Preview playback failed. Open the timeline to render or export another copy.")}/>
            : <div className="short-placeholder">{error ? "Preview failed" : busy ? "Preparing preview…" : "Preview paused"}</div>}
          <h2>#{index + 1} <span>{+duration.toFixed(3)} s</span></h2>
          <p className="short-range">Source {timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</p>
          <p>{candidate.explanations[0]}</p>
          {candidate.explanations.length > 1 && <details className="short-evidence">
            <summary>More evidence</summary>
            <ul>{candidate.explanations.slice(1).map(reason => <li key={reason}>{reason}</li>)}</ul>
          </details>}
          {!candidate.excerpt && <small>Captions unavailable · No timed dialogue for this pick</small>}
          {error && <p role="alert">{error}</p>}
          <div className="shorts-actions">
            <Button variant="outline" size="sm" asChild><a href={`#editor/${id}/manual`} target="_blank" rel="noopener">Open timeline</a></Button>
          </div>
          <fieldset className="short-exports">
            <legend>Export MP4</legend>
            {formats.map(({ format, label, detail }) => {
              const key = `${id}-${format}`
              const name = `Reelio-${index + 1}-${format}`
              const size = format === "original" && source.asset?.resolution
                ? `${source.asset.resolution.width} × ${source.asset.resolution.height}` : detail
              return <div key={format}>
                {exports[key] ? <Button size="sm" variant="secondary" asChild>
                  <a href={exports[key]} download={`${name}.mp4`} aria-label={`Download ${label}`}><Download size={15}/>{label}</a>
                </Button> : <Button size="sm" disabled={busy} onClick={() => void run("export", async (signal, report) => {
                  const prefix = `Short ${index + 1} · ${label}`
                  report(`${prefix} · Queuing export`)
                  const url = await exportShort(source.project!, short, format, name, signal,
                    (stage, percent) => report(`${prefix} · ${stage}`, percent))
                  setExports(current => ({ ...current, [key]: url }))
                })}>{label}</Button>}
                <small>{exports[key] ? "Download" : format === "original" ? "Full frame" : "9:16"} · {size}</small>
              </div>
            })}
          </fieldset>
        </article>
      })}
    </div>}
  </section>
}
