import { useCallback, useEffect, useRef, useState } from "react"
import { Download } from "lucide-react"
import { Button } from "@/components/ui/button"
import { editTimeline } from "@/lib/projects"
import type {Treatment} from "@/lib/shorts"
import { rememberResults, recentResults, reopenResults, captionDraft, describe, exportShorts, generateShorts, buildDrafts, withShort, type Pool, type Draft, type Progress, type RankingMode, type Source } from "@/lib/shorts"

import DirectorPanel from "@/DirectorPanel"
import ShortCaptions, {type SpeechRun} from "@/ShortCaptions"
import ReadyTemplates from "@/ReadyTemplates"
import { TemplatePanel } from "@/TemplatePanel"
import { byId, type Look, type Starter } from "@/lib/shortTemplates"
import ShortSetup from "@/ShortSetup"
import ShortMetadata from "@/ShortMetadata"
import {formatTimestamp as timestamp} from "@/lib/time"
import ShortDuration from "@/ShortDuration"
import ShortEdit from "@/ShortEdit"
import ShortCanvas from "@/ShortCanvas"
import CanvasExports from "@/CanvasExports"
import {dimensions,shortCanvas} from "@/lib/canvas"
import ShortPlayer from "@/ShortPlayer"
import { clippingRequest, clippingSend, type Layout, type Variant, type Short } from "@/lib/clipping"

const formats = [
  { format: "vertical", label: "Export Vertical", detail: "720 × 1280" },
  { format: "horizontal", label: "Export Horizontal", detail: "1280 × 720" },
  { format: "original", label: "Original quality", detail: "Source size" },
] as const

type Format = typeof formats[number]["format"]
function exportKey(short: Short, format: Format) {
  return `${short.project_id}-${short.revision}-${format}-${format === "original" ? "" : JSON.stringify(short.layouts?.[format])}`
}

export default function GenerateShorts({visible=true,gallery=false,onGalleryChange}:{
  visible?:boolean
  gallery?:boolean
  onGalleryChange?:(visible:boolean)=>void
}) {
  const [starter,setStarter]=useState<Starter>()
  const [reset,restart] = useState(0)
  const [category,choose] = useState("")
  const [setup,configure] = useState(true)
  const showGallery = gallery && setup && !category
  useEffect(() => { onGalleryChange?.(showGallery) }, [onGalleryChange, showGallery])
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
  const [framing,setFraming]=useState(false)
  const busy = !!progress || saving || framing

  const recent = setup && !category && gallery ? recentResults() : undefined
  const [durationEdit, setDurationEdit] = useState<Record<string,number>>({})
  const [redo, setRedo] = useState<Record<string,number>>({})
  async function recipeHistory(action:"undo"|"redo"){
    if(!parent || busy) return
    setSaving(true)
    setError("")
    try {
      const next=await editTimeline(id,short.revision,action)
      if (action==="redo" && durationEdit[id]===short.revision-1) setDurationEdit(prev=>({...prev,[id]:next.revision}))
      setRedo(prev=>({...prev,[id]:next.can_redo?next.revision:-1}))
      merge([await clippingRequest<Short>(parent,`/shorts/${id}`)])
      showPanel(undefined)
      openDirector(undefined)
      regenerate(0)
    } catch(e){setError(describe(e))}
    finally{setSaving(false)}
  }
  const [panel,showPanel]=useState<"quick"|"one"|"checked"|"all">()
  const [regeneration,regenerate]=useState(0)
  const whole=!!treatment?.options.whole
  const parent=source?.project
  const merge=useCallback((items:Short[])=>{
    const saved=new Map(items.map(s=>[s.project_id,s]))
    setDrafts(current=>current.map(d=>{
      const fresh=saved.get(d.short.project_id)
      return fresh && fresh.revision>=d.short.revision ? withShort(d.candidate,fresh) : d
    }))
  },[])

  useEffect(()=>{
    if(!gallery || setup || !parent || !source?.asset || !drafts.length || !treatment) return
    rememberResults({project:parent,asset:source.asset.id,children:drafts.map(d=>d.short.project_id),mode,target,treatment})
  },[gallery,setup,parent,source,drafts,mode,target,treatment])

  function reopen() {
    if (!recent) return
    void run("generate",async (signal,report)=>{
      report("Loading saved projects")
      const saved=await reopenResults(recent,signal)
      signal.throwIfAborted()
      const template=byId[recent.treatment.template_id]
      setSource(saved.source)
      setStarter({...saved.source,template,whole:!!recent.treatment.options.whole,width:recent.treatment.options.width})
      setMode(recent.mode)
      setTarget(recent.target)
      setTreatment(recent.treatment)
      setPool({treatment:recent.treatment,revision:0,path:"",alternatives:[]})
      setDrafts(saved.drafts)
      setChecked([])
      setSummary("")
      setExports({})
      regenerate(0)
      showPanel(undefined)
      openDirector(undefined)
      setEditing(false)
      select(0)
      choose(template.category)
      configure(false)
    })
  }

  // The manual editor works on this same child project. Read only its current
  // revision on return, never reconstruct the cut from a flattened export.
  useEffect(()=>{
    if(!parent || !id || setup)return
    const controller=new AbortController()
    const refresh=async()=>{
      if(document.hidden || active.current)return
      try {
        const next=await clippingRequest<Short>(parent,`/shorts/${id}`,{signal:controller.signal})
        if(!controller.signal.aborted && next.revision!==short?.revision)merge([next])
      }catch(e){if(!controller.signal.aborted)setError(describe(e))}
    }
    window.addEventListener("focus",refresh)
    const listener=(event:StorageEvent)=>{
      const changed=event.key?.split("reelio:timeline:")[1]
      if(!changed || !drafts.some(d=>d.short.project_id===changed))return
      void clippingRequest<Short>(parent,`/shorts/${changed}`,{signal:controller.signal})
        .then(next=>merge([next])).catch(e=>{if(!controller.signal.aborted)setError(describe(e))})
    }
    window.addEventListener("storage",listener)
    return ()=>{controller.abort();window.removeEventListener("focus",refresh);window.removeEventListener("storage",listener)}
  },[id,parent,short?.revision,merge,setup,drafts])

  const allIds=drafts.map(d=>d.short.project_id)
  async function applyLook(look:Look,targets?:string[]) {
    const ids=targets??(panel==="checked"?checked:panel==="all"?allIds:[id])
    const items=drafts.filter(d=>ids.includes(d.short.project_id)).map(({short:s})=>({project_id:s.project_id,revision:s.revision}))
    if(!parent||!items.length)return
    setSaving(true)
    setError("")
    try{
      const changed=await clippingSend<{items:Short[]}>(parent,"/templates",{items,look},"PUT")
      merge(changed.items)
      showPanel(undefined)
      openDirector(undefined)
      regenerate(0)
    }catch(e){setError(describe(e))}
    finally{setSaving(false)}
  }

  function captions(ids:string[]){
    if(!parent)return
    const work=drafts.filter(d=>ids.includes(d.short.project_id) && !d.short.captioned)
    void run("generate",async(signal,report)=>{
      const failures:string[]=[]
      for(const [i,d] of work.entries()){
        signal.throwIfAborted()
        const stage=(message:string)=>report(`Captions · ${i+1} of ${work.length} · ${message}`)
        stage("Checking saved dialogue")
        try{merge([await captionDraft(parent,d,signal,stage)])}
        catch(e){signal.throwIfAborted();failures.push(`Short ${drafts.indexOf(d)+1} · ${describe(e)}`)}
      }
      if(failures.length)throw new Error(failures.join(" "))
    })
  }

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
    showPanel(undefined)
    regenerate(0)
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
      if (path === "duration") setDurationEdit(prev=>({...prev,[id]:saved.revision}))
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

  function renderExports(ids:string[], outputs: Format[], download=false) {
    void run("export", async (signal, report) => {
      const files={...exports}
      for (const format of outputs) {
        const pending = drafts.flatMap(({short}, i) =>
          ids.includes(short.project_id) && !exports[exportKey(short, format)] ? [{short, name:`Reelio-${i+1}-${format}`}] : [])
        if (!pending.length) continue
        report(`Queuing ${format} export`)
        await exportShorts(source!.project!, pending, format, signal, report, (short, output) => {
          files[exportKey(short,format)]=output
          setExports(current => ({...current, [exportKey(short,format)]:output}))
        }).catch(error => {
          signal.throwIfAborted()
          throw new Error(`${format} export failed. ${describe(error)} Choose the same export again to reuse completed files.`)
        })
      }
      if(download && ids.length) {
        const entries=drafts.filter(({short})=>ids.includes(short.project_id))
        const query=new URLSearchParams()
        for(const {short} of entries){
          query.append("batch",files[exportKey(short,"vertical")].batch)
          query.append("short",short.project_id)
        }
        const a=document.createElement("a")
        a.href=entries.length===1?files[exportKey(entries[0].short,"vertical")].url:`/api/projects/${source!.project}/clipping/archive?${query}`
        a.download=entries.length===1?"reelio.mp4":"reelio.zip"
        a.click()
      }
    })
  }

  return <>
    <div hidden={!setup}>
      {gallery && setup && !category && recent && <div className="shorts-actions">
        <Button variant="outline" disabled={busy} onClick={reopen}>{progress?.stage??"Resume last results"}</Button>
        {error && <p role="alert">{error}</p>}
      </div>}
      <ShortSetup key={category+reset} category={category} starter={starter}
        choose={value=>{choose(value);setStarter(undefined); setSource(undefined)}} start={generate}/>
      {showGallery && <ReadyTemplates start={item=>{
        setStarter(item);choose(item.template.category);configure(true);restart(v=>v+1)
        window.scrollTo(0,0)
      }}/>}
    </div>
    {!setup && source && <section className="shorts-workspace" aria-label="Generate Shorts">
    <div className="shorts-heading">
      <div><h1>{whole ? "Your video" : drafts.length ? "Your Shorts" : "Generate Shorts"}</h1>
        <p>{source.file?.name ?? source.asset?.filename} · {short?.template??treatment?.style.name} · {whole?"Entire video":mode === "dialogue" ? "Complete thoughts" : mode === "auto" ? "Auto" : mode === "visual_first" ? "Visual-first" : "Voice reactions"}</p>
        {drafts.length > 0 && <strong aria-live="polite">Short {index + 1} of {drafts.length}</strong>}
      </div>
      {!busy && <div className="shorts-actions">
        {!whole && source.asset && <Button variant="secondary" onClick={() => generate(source, mode === "auto" ? "voice_reactions" : "auto")}>
          {mode === "auto" ? "Find voice reactions" : "Run Auto"}
        </Button>}
        {!whole && source.asset && mode !== "visual_first" && <Button variant="secondary" onClick={() => generate(source, "visual_first")}>Run Visual-first</Button>}
        <Button variant="outline" onClick={() => configure(true)}>Change clipping mode</Button>
        <Button variant="secondary" onClick={() => { configure(true);setStarter(undefined);restart(n=>n+1);setSource(undefined); setError(""); setCancelled(false) }}>Choose another video</Button>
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
        onClick={() => renderExports(checked, format === "both" ? ["vertical","horizontal"] : [format])}>Export selected · {format==="vertical"&&drafts.some(d=>d.short.canvas)?"canvas":format}</Button>)}
      {drafts.map(({short}, i) => checked.includes(short.project_id) && formats.slice(0,2).map(({format}) => {
        const url = exports[exportKey(short, format)]?.url
        return url && <a key={url} download={`Reelio-${i+1}-${format}.mp4`} href={url}>↓ Short {i+1} · {format}</a>
      }))}
    </div>}
    {selected && <div className="production-actions">
      {(short.recipe || redo[id]===short.revision) && <div className="shorts-actions">
        {short.recipe && <><strong className="capitalize">{short.recipe.intensity} edit</strong>
          <span>{short.beat_cuts_us?.length??0} beat cuts · {short.speed_ramps??0} speed ramps</span>
          <Button size="sm" disabled={busy} variant="outline" onClick={()=>recipeHistory("undo")}>Undo last edit</Button></>}
        {redo[id]===short.revision && <Button size="sm" disabled={busy} variant="outline" onClick={()=>recipeHistory("redo")}>Redo last edit</Button>}
      </div>}
      <div className="shorts-actions">
        <Button disabled={busy} size="sm" onClick={()=>showPanel("one")}>Change Template</Button>
        <Button disabled={busy} variant="outline" size="sm" onClick={()=>showPanel("quick")}>Quick Customize</Button>
        {!short.captioned && <Button size="sm" disabled={busy} variant="outline" onClick={()=>captions([id])}>Generate Captions</Button>}
        <Button size="sm" variant="outline" disabled={busy} onClick={()=>{openDirector(undefined);regenerate(n=>n+1)}}>Regenerate</Button>
        <Button size="sm" variant="secondary" asChild><a href={`#editor/${id}/manual`} target="_blank" rel="noopener">Open in Editor</a></Button>
        <Button disabled={busy} size="sm" onClick={()=>renderExports([id],["vertical"],true)}><Download size={15}/>Download</Button>
      </div>
      {drafts.length>1 && <div className="shorts-actions">
        <Button disabled={busy} size="sm" variant="outline" onClick={()=>showPanel("all")}>Apply Template to All</Button>
        <Button disabled={busy||!checked.length} size="sm" variant="outline" onClick={()=>showPanel("checked")}>Apply Template to Selected</Button>
        <Button disabled={busy||!drafts.some(d=>checked.includes(d.short.project_id)&&!d.short.captioned)} size="sm" variant="outline" onClick={()=>captions(checked)}>Generate Captions for Selected</Button>
        <Button disabled={busy||!checked.length} size="sm" variant="secondary" onClick={()=>renderExports(checked,["vertical"],true)}>Download Selected</Button>
        <Button disabled={busy} size="sm" variant="secondary" onClick={()=>renderExports(allIds,["vertical"],true)}>Download All</Button>
      </div>}
      <small>Captions use saved dialogue first. Generate Captions authorizes local Whisper tiny for the chosen clips only.</small>
      {panel && source.asset && <TemplatePanel key={panel+id+short.revision} project={source.project!} asset={source.asset}
        canvasActive={!!short.canvas} recipe={short.recipe} template={short.template_id??treatment?.template_id} width={short.output?.width} background={short.background}
        layout={short.layouts?.vertical} disabled={busy||panel==="checked"&&!checked.length} quick={panel==="quick"}
        label={panel==="quick"?"Save customization":panel==="checked"||panel==="all"?`Apply to ${panel==="all"?drafts.length:checked.length} videos`:"Apply template"}
        apply={applyLook} close={()=>showPanel(undefined)}/>}
    </div>}
    {selected && <div className="shorts-grid">
      <nav className="short-list" aria-label="Generated shorts">{drafts.map(({short, candidate}, i) =>
        <div key={short.project_id}>
        <input type="checkbox" aria-label={`Select short ${i+1}`} disabled={busy || short.review === "rejected"} checked={checked.includes(short.project_id)}
          onChange={e => setChecked(e.target.checked ? [...checked, short.project_id] : checked.filter(key => key !== short.project_id))}/>
        <button aria-label={`Short ${i + 1}`} aria-pressed={index === i} disabled={saving||framing} onClick={() => {select(i);showPanel(undefined);regenerate(0); setEditing(false);openDirector(undefined)}}>
          <img alt="" loading="lazy" src={`/api/projects/${source.project}/assets/${candidate.asset_id}/thumbnail?at_us=${candidate.moment_us ?? Math.floor((candidate.start_us + candidate.end_us) / 2)}`}/>
          <span>Short {i + 1}<small>{timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</small>{!whole && candidate.score != null && <small>Quality {Math.round(candidate.score*100)}/100</small>}{candidate.lower_confidence && <small>Lower confidence</small>}</span>
        {short.review && short.review !== "pending" && <small>{short.review}</small>}
        </button>
        <Button size="sm" variant="ghost" disabled={saving||framing} onClick={()=>{select(i);setEditing(false);openDirector("agent")}}>Edit with Agent</Button></div>)}</nav>
      <article key={id}>
          <div className="shorts-actions short-toolbar">
            <h2 aria-live="polite">Short {index + 1} · {+duration.toFixed(3)} s</h2>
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
          {!editing && !director && source.asset?.kind==="video" && <>
            <ShortDuration short={short} start={candidate.start_us} end={candidate.end_us} disabled={busy} sourceLength={source.asset.duration_us}
              step={(edge,seconds)=>void update("duration",{edge,seconds})}/>
            {!short.recipe && durationEdit[id]===short.revision &&
              <Button size="sm" variant="ghost" disabled={busy} onClick={()=>recipeHistory("undo")}>Undo duration change</Button>}
          </>}
          {editing && <ShortEdit draft={selected} disabled={busy} save={body => update("edit",body)}/>}
          {!visible?null:director?<DirectorPanel key={director+short.revision} scope={{project:source.project!,short,manual:director==="manual",apply:body=>update("proposal",body),close:()=>openDirector(undefined)}}/>:
          <ShortCanvas short={short} original={resolution??{width:1920,height:1080}} duration={duration} pending={setFraming} disabled={saving||!!progress} all={allIds.length>1} save={(canvas,all)=>applyLook({canvas},all?allIds:[id])}>
          <ShortPlayer key={id+":"+short.revision+":"+regeneration} regenerate={regeneration>0} project={source.project!} short={short} duration={duration} save={save} thumbnail={thumbnail_us => update("thumbnail",{thumbnail_us})}
            disabled={busy} aspect={resolution ? resolution.width / resolution.height : 16 / 9}/></ShortCanvas>}
          <p className="short-range">Source {timestamp(candidate.start_us)} – {timestamp(candidate.end_us)}</p>
          {!whole && candidate.components && <div className="shorts-actions text-sm">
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
            <ShortCaptions key={short.revision} job={speech[speechKey]} setJob={saveSpeech} draft={selected} disabled={busy} preset={byId[short.template_id??""]?.style.captions??treatment?.style.captions ?? "podcast"} apply={body => update("captions",body)}/> :
            !candidate.excerpt && <small>Captions unavailable · No timed dialogue for this pick</small>)}

          <CanvasExports key={short.revision} project={id} revision={short.revision} canvas={shortCanvas(short)} original={resolution??{width:1920,height:1080}} disabled={busy}/>
          <fieldset ref={exportPanel} className="short-exports">
            <legend>Export MP4</legend>
            {formats.map(({ format, label, detail }) => {
              const key = exportKey(short,format)
              const name = `Reelio-${index + 1}-${short.canvas&&format==="vertical"?"canvas":format}`
              const canvasSize=dimensions(shortCanvas(short),resolution??{width:1920,height:1080})
              const canvasOutput=short.canvas&&format==="vertical"
              const size = format==="horizontal"&&short.canvas?.edge===1080?"1920 × 1080":canvasOutput ? canvasSize.width+" × "+canvasSize.height : format === "original" && source.asset?.resolution
                ? `${source.asset.resolution.width} × ${source.asset.resolution.height}` : format==="vertical" && short.output?.width===1080?"1080 × 1920":detail
              return <div key={format}>
                {exports[key] ? <Button size="sm" variant="secondary" asChild>
                  <a href={exports[key].url} download={`${name}.mp4`} aria-label={`Download ${canvasOutput?"canvas":label.replace("Export ", "")}`}><Download size={15}/>{canvasOutput?"Canvas":label.replace("Export ", "")}</a>
                </Button> : <Button size="sm" disabled={busy} onClick={() => renderExports([id],[format])}>{canvasOutput?"Export canvas":label}</Button>}
                <small>{exports[key] ? "Download" : format === "original" ? "Full frame" : canvasOutput?short.canvas?.aspect:format === "vertical" ? "9:16" : "16:9"} · {size}</small>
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
