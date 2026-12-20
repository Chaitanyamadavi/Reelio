import { useCallback, useEffect, useRef, useState } from "react"
import { Download } from "lucide-react"
import { Button } from "@/components/ui/button"
import type {Treatment} from "@/lib/shorts"
import { describe, exportShorts, generateShorts, buildDrafts, withShort, type Pool, type Draft, type Progress, type RankingMode, type Source } from "@/lib/shorts"

import DirectorPanel from "@/DirectorPanel"
import ShortCaptions, {type SpeechRun} from "@/ShortCaptions"
import ShortSetup from "@/ShortSetup"
import ShortMetadata from "@/ShortMetadata"
import ShortEdit from "@/ShortEdit"
import ShortPlayer from "@/ShortPlayer"
import { clippingSend, type Layout, type Variant, type Short } from "@/lib/clipping"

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

export default function GenerateShorts({visible=true}:{visible?:boolean}) {
  const [reset,restart] = useState(0)
  const [category,choose] = useState("")
  const [setup,configure] = useState(true)
  const [treatment,setTreatment] = useState<Treatment>()
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  const [mode, setMode] = useState<RankingMode>("auto")
  const [source, setSource] = useState<Source>()
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [summary, setSummary] = useState("")
  const [index, select] = useState(0)
  const [saving, setSaving] = useState(false)
  const [target, setTarget] = useState(10)
  const [pool, setPool] = useState<Pool>()
  const [director,openDirector]=useState<"agent"|"manual">()
  const [editing, setEditing] = useState(false)
  const [checked, setChecked] = useState<string[]>([])
  const approved = drafts.filter(d => d.short.review === "approved").map(d => d.short.project_id)
  const exportPanel = useRef<HTMLFieldSetElement>(null)
  const selected = drafts[index]
  const short = selected?.short
  const id = short?.project_id
  const candidate = selected?.candidate
  // Preserve each approved speech job when switching between draft previews.
  const [speech, setSpeech] = useState<Record<string, SpeechRun>>({})
  const speechKey = id + "/" + short?.revision
  const saveSpeech = useCallback((job: SpeechRun) => {
    setSpeech(current => ({...current, [speechKey]:job}))
  }, [speechKey])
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

  function generate(next: Source, selected = mode, count = target, style = treatment!) {
    document.scrollingElement?.scrollTo?.({top:0,behavior:"instant"})
    configure(false)
    openDirector(undefined)
    setTarget(count)
    setTreatment(style)
    setMode(selected)
    setSource(next)
    select(0)
    setChecked([])
    setEditing(false)
    setDrafts([])
    setSpeech({})
    setSummary("")
    setExports({})
    void run("generate", (signal, report) => generateShorts(next, selected, signal, report, (results, message, pool) => {
      setPool(pool)
      setDrafts(results)
      setSummary(message)
    }, setSource, count, style))
  }
  async function update(path:string, body:object) {
    setSaving(true)
    setError("")
    try {
      const saved = await clippingSend<Short>(source!.project!, `/shorts/${id}/${path}`, {revision:short.revision, ...body}, "PUT")
      setDrafts(current => current.map(d => d.short.project_id === id ? withShort(d.candidate, saved) : d))
      if (saved.review !== "approved") setChecked(ids => ids.filter(key => key !== id))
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
      openDirector(undefined)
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
      for (const format of outputs) {
        const pending = drafts.flatMap(({short}, i) =>
          ids.includes(short.project_id) && !exports[exportKey(short, format)] ? [{short, name:`Reelio-${i+1}-${format}`}] : [])
        if (!pending.length) continue
        report(`Queuing ${format} export`)
        await exportShorts(source!.project!, pending, format, signal, report, (short, output) => {
          setExports(current => ({...current, [exportKey(short,format)]:output}))
        }).catch(error => {
          signal.throwIfAborted()
          throw new Error(`${format} export failed. ${describe(error)} Choose the same export again to reuse completed files.`)
        })
      }
    })
  }

  return <>
    <div hidden={!setup}>
      <ShortSetup key={category+reset} category={category}
        choose={value=>{choose(value); setSource(undefined)}} start={generate}/>
    </div>
    {!setup && source && <section className="shorts-workspace" aria-label="Generate Shorts">
    <div className="shorts-heading">
      <div><h1>{drafts.length ? "Your Shorts" : "Generate Shorts"}</h1>
        <p>{source.file?.name ?? source.asset?.filename} · {treatment?.style.name} · {mode === "dialogue" ? "Complete thoughts" : mode === "auto" ? "Auto" : mode === "visual_first" ? "Visual-first" : "Voice reactions"}</p>
        {drafts.length > 0 && <strong aria-live="polite">Short {index + 1} of {drafts.length}</strong>}
      </div>
      {!busy && <div className="shorts-actions">
        {source.asset && <Button variant="secondary" onClick={() => generate(source, mode === "auto" ? "voice_reactions" : "auto")}>
          {mode === "auto" ? "Find voice reactions" : "Run Auto"}
        </Button>}
        {source.asset && mode !== "visual_first" && <Button variant="secondary" onClick={() => generate(source, "visual_first")}>Run Visual-first</Button>}
        {source.project && <Button variant="outline" asChild><a href={`#editor/${source.project}/manual`}>Open source project</a></Button>}
        <Button variant="outline" onClick={() => configure(true)}>Change template</Button>
        <Button variant="secondary" onClick={() => { configure(true);restart(n=>n+1);setSource(undefined); setError(""); setCancelled(false) }}>Choose another video</Button>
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
        <button aria-label={`Short ${i + 1}`} aria-pressed={index === i} disabled={saving} onClick={() => {select(i); setEditing(false);openDirector(undefined)}}>
          <img alt="" loading="lazy" src={`/api/projects/${source.project}/assets/${candidate.asset_id}/thumbnail?at_us=${candidate.moment_us ?? Math.floor((candidate.start_us + candidate.end_us) / 2)}`}/>
          <span>Short {i + 1}<small>{timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</small>{candidate.score != null && <small>Quality {Math.round(candidate.score*100)}/100</small>}{candidate.lower_confidence && <small>Lower confidence</small>}</span>
        {short.review && short.review !== "pending" && <small>{short.review}</small>}
        </button>
        <Button size="sm" variant="ghost" disabled={saving} onClick={()=>{select(i);setEditing(false);openDirector("agent")}}>Edit with Agent</Button></div>)}</nav>
      <article key={id}>
          <div className="shorts-actions short-toolbar">
            <h2>Short {index + 1} · {+duration.toFixed(3)} s</h2>
            <Button size="sm" disabled={saving} onClick={()=>{setEditing(false);openDirector("agent")}}>Edit with Agent</Button>
            <Button size="sm" variant="outline" disabled={saving} onClick={()=>{setEditing(false);openDirector("manual")}}>Captions & motion</Button>
            {short.proposal_revision===short.revision&&<Button variant="outline" size="sm" disabled={busy} onClick={()=>update("undo",{})}>Undo edit</Button>}
            <Button variant="outline" size="sm" disabled={busy} onClick={() => {openDirector(undefined);setEditing(!editing)}}>{editing ? "Close edit" : "Edit"}</Button>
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
          {!visible?null:director?<DirectorPanel key={director+short.revision} scope={{project:source.project!,short,manual:director==="manual",apply:body=>update("proposal",body),close:()=>openDirector(undefined)}}/>:
          <ShortPlayer key={short.revision} project={source.project!} short={short} duration={duration} save={save} thumbnail={thumbnail_us => update("thumbnail",{thumbnail_us})}
            disabled={busy} aspect={resolution ? resolution.width / resolution.height : 16 / 9}/>}
          <p className="short-range">Source {timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</p>
          {candidate.components && <div className="shorts-actions text-sm">
            <strong>Candidate quality {Math.round(candidate.score * 100)}/100</strong>
            {["hook","context","visual","payoff","voice_impact"].map(key => candidate.components[key] != null && (key !== "context" || candidate.excerpt) &&
              <span key={key} className="rounded-md bg-muted px-2 py-1 capitalize">{key.replace("_"," ")} {Math.round(candidate.components[key]*100)}%</span>)}
            {!!short.removed_us && <span>{(short.removed_us/1e6).toFixed(1)} s trimmed</span>}
          </div>}
          <p className="short-reason">{candidate.explanations[0]}</p>
          {candidate.explanations.length > 1 && <details className="short-evidence">
            <summary>More evidence</summary>
            <ul>{candidate.explanations.slice(1).map(reason => <li key={reason}>{reason}</li>)}</ul>
          </details>}
          {!short.captioned && (source.asset?.has_audio ?
            <ShortCaptions key={short.revision} job={speech[speechKey]} setJob={saveSpeech} draft={selected} disabled={busy} preset={treatment?.style.captions ?? "podcast"} apply={body => update("captions",body)}/> :
            !candidate.excerpt && <small>Captions unavailable · No timed dialogue for this pick</small>)}
          <div className="shorts-actions">
            <Button variant="outline" size="sm" asChild><a href={`#editor/${id}/manual`} target="_blank" rel="noopener">Open timeline</a></Button>
            <Button variant="outline" size="sm" asChild><a href={`#editor/${id}`} target="_blank" rel="noopener">Refine with AI</a></Button>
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
  </section>}
  </>
}
