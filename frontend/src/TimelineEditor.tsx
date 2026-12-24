import { EditorTemplates } from "@/TemplatePanel"
import AgentEdit from "@/AgentEdit"
import SceneEditor from "@/SceneEditor"
import VisualEditor from "@/VisualEditor"
import BackgroundEditor from "@/BackgroundEditor"
import type { Background } from "@/lib/background"
import { editVisual, nameOf } from "@/lib/visual"
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { createPortal } from "react-dom"
import { Download, Redo2, Undo2 } from "lucide-react"
import CanvasExports from "@/CanvasExports"
import {projectCanvas,draftTimeline,type Change} from "@/lib/canvas"
import {editCamera} from "@/lib/camera"
import ProgramPreview from "@/ProgramPreview"
import SkillPanel from "@/SkillPanel"
import DirectorPanel from "@/DirectorPanel"
import CameraEditor from "@/CameraEditor"
import AudioEditor from "@/AudioEditor"
import { audioLength } from "@/lib/audio"
import ExportPanel from "@/ExportPanel"
import MotionEditor from "@/MotionEditor"
import TypographyEditor from "@/TypographyEditor"
import { seconds, timestamp } from "@/lib/time"
import { Button } from "@/components/ui/button"
import { editTimeline, loadTimeline, type Clip, type CutEdit, type Project, type TimelineState } from "@/lib/projects"

const inputClass = "h-9 min-w-0 rounded-md border bg-background px-2 text-sm disabled:opacity-50"
const duration = (clip: Clip) => clip.source_end_us - clip.source_start_us
const endTime = (clip: Clip) => clip.timeline_start_us + duration(clip)

function ClipControls({
  clip, busy, submit,
}: { clip: Clip; busy: boolean; submit: (build: () => CutEdit) => void }) {
  function formEdit(event: FormEvent<HTMLFormElement>, build: (fields: FormData) => CutEdit) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    submit(() => build(fields))
  }

  return (
    <fieldset disabled={busy} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-3">
      <legend className="px-1 text-sm font-medium">Selected clip</legend>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "trim", clip_id: clip.id,
        source_start_us: timestamp(fields, "start"), source_end_us: timestamp(fields, "end"),
      }))}>
        <label className="grid gap-1 text-xs">Source start (s)
          <input className={inputClass} name="start" inputMode="decimal" required defaultValue={seconds(clip.source_start_us)} />
        </label>
        <label className="grid gap-1 text-xs">Source end (s)
          <input className={inputClass} name="end" inputMode="decimal" required defaultValue={seconds(clip.source_end_us)} />
        </label>
        <Button variant="secondary">Trim</Button>
      </form>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "split", clip_id: clip.id, timeline_time_us: timestamp(fields, "split"),
      }))}>
        <label className="grid gap-1 text-xs">Split at timeline time (s)
          <input className={inputClass} name="split" inputMode="decimal" required defaultValue={seconds(clip.timeline_start_us + Math.floor(duration(clip) / 2))} />
        </label>
        <Button variant="secondary">Split</Button>
      </form>
      <form className="grid content-start gap-2" onSubmit={(event) => formEdit(event, (fields) => ({
        operation: "move", clip_id: clip.id, timeline_start_us: timestamp(fields, "position"),
      }))}>
        <label className="grid gap-1 text-xs">Timeline start (s)
          <input className={inputClass} name="position" inputMode="decimal" required defaultValue={seconds(clip.timeline_start_us)} />
        </label>
        <Button variant="secondary">Move</Button>
      </form>
      <div className="flex flex-wrap gap-2 sm:col-span-3">
        <Button type="button" variant="secondary" onClick={() => submit(() => ({ operation: "delete", clip_id: clip.id }))}>Delete</Button>
        <Button type="button" variant="secondary" onClick={() => submit(() => ({ operation: "ripple_delete", clip_id: clip.id }))}>Ripple delete</Button>
      </div>
    </fieldset>
  )
}

export default function TimelineEditor({ project, library, importAudio, automation }: { project: Project; library?: ReactNode; importAudio?: ReactNode; automation?: boolean }) {
  const { id, assets } = project
  const [state, setState] = useState<TimelineState | null>(null)
  useEffect(() => {
    if (state?.revision === undefined) return
    try { localStorage.setItem("reelio:timeline:" + id, String(state.revision)) }
    catch { /* The results view also checks the revision on focus. */ }
  }, [id, state?.revision])
  const [attempt, setAttempt] = useState(0)
  const [selectedId, setSelectedId] = useState("")
  const [sceneId, setSceneId] = useState("")
  const [selectedOverlay, setSelectedOverlay] = useState<{ id: string; type: "caption" | "motion" } | null>(null)
  const [error, setError] = useState("")
  const [saving, setBusy] = useState(false)
  const [draft, draftBackground] = useState<{revision:number; value:Background | null}>()
  const pending = draft && state?.revision === draft.revision ? draft : undefined
  const [framing,setFraming]=useState<{revision:number;edits:Change[]}>()
  const nextFrame=framing&&framing.revision===state?.revision?framing:undefined
  const busy = saving || !!pending || !!nextFrame
  const liveTimeline = nextFrame&&state?nextFrame.edits.reduce(draftTimeline,state.timeline):pending && state ? {...state.timeline,background:pending.value ?? undefined} : state?.timeline
  useEffect(()=>{
    if(!nextFrame)return
    const timer=window.setTimeout(async()=>{
      setBusy(true)
      try{
        let revision = nextFrame.revision
        for(const change of nextFrame.edits){
          const next=await editCamera(id,revision,{operation:"canvas",change})
          revision=next.revision
          setState(current=>!current||next.revision>=current.revision?next:current)
        }
      }catch(e){setError(e instanceof Error?e.message:"Could not save canvas settings.")}
      finally{setFraming(current=>current===nextFrame?undefined:current);setBusy(false)}
    },300)
    return ()=>window.clearTimeout(timer)
  },[id,nextFrame])
  useEffect(() => {
    if (!pending) return
    const timer = window.setTimeout(async () => {
      setBusy(true)
      try {
        const edit = pending.value ? {settings:pending.value} : {remove:true}
        const next = await editVisual(id,pending.revision,{operation:"video_background",...edit},AbortSignal.timeout(15000))
        setState(current => !current || next.revision >= current.revision ? next : current)
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not save the background.")
      } finally {
        draftBackground(current => current === pending ? undefined : current)
        setBusy(false)
      }
    }, 300)
    return () => window.clearTimeout(timer)
  }, [id,pending])
  const [typographyOpen, setTypographyOpen] = useState(false)
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [panel, selectPanel] = useState<"director" | "inspector" | "scenes" | "export" | "background">(project.timeline?.background || project.timeline?.production ? "background" : automation === false ? "inspector" : "director")
  const inspector = useRef<HTMLElement>(null)
  function setPanel(next: typeof panel, target?: string) {
    selectPanel(next)
    if (inspector.current) inspector.current.scrollTop = 0
    if (target) requestAnimationFrame(() => {
      const section = inspector.current?.querySelector<HTMLElement>(target)
      if (section instanceof HTMLDetailsElement) section.open = true
      section?.scrollIntoView?.({ block: "start", behavior: "instant" })
    })
  }
  const [directorOpened, setDirectorOpened] = useState(false)
  function openDirector() { setDirectorOpened(true); setPanel("director", "[data-production]") }
  function openSkills() { setDirectorOpened(true); setPanel("director", "[data-skills]") }
  const [renderedPreview, setRenderedPreview] = useState<{ url: string; revision: number }>()
  const [seePreview, setSeePreview] = useState(true)
  const showExport = panel === "export"
  const [mode, setMode] = useState<"eco" | "balanced" | "performance">("eco")
  const [scenesOpened, setScenesOpened] = useState(false)
  function openScenes() { setScenesOpened(true); setPanel("scenes") }
  const [cameraOpen, setCameraOpen] = useState(false)
  const [visualOpen, setVisualOpen] = useState(false)
  const [visualEffect, setVisualEffect] = useState<string>()
  const [audioOpen, setAudioOpen] = useState(false)
  const [audioSelection, setAudioSelection] = useState<{ trackId: string; clipId?: string }>()
  const [motionOpen, setMotionOpen] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    let loaded = false

    async function refreshTimeline(initial = false) {
      try {
        if (!initial && document.hidden) return
        const next = await loadTimeline(id, controller.signal)
        if (!controller.signal.aborted) {
          setState((current) => !current || next.revision > current.revision ? next : current)
          if (!loaded) setError("")
          loaded = true
        }
      } catch (error) {
        if (initial && !controller.signal.aborted) {
          setError(error instanceof Error ? error.message : "Could not load the timeline.")
        }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void refreshTimeline(), 2000)
      }
    }

    void refreshTimeline(true)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [id, attempt, assets.length])

  async function submit(build: () => CutEdit | "undo" | "redo") {
    if (!state || busy) return
    setError("")
    setBusy(true)
    try {
      const updated = await editTimeline(id, state.revision, build())
      setState((current) => !current || updated.revision >= current.revision ? updated : current)
    } catch (error) {
      setError(error instanceof Error ? error.message : "The timeline edit failed.")
    } finally {
      setBusy(false)
    }
  }

  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const asset = assets.find(({ id }) => id === fields.get("asset"))
    const trackId = String(fields.get("track") || "")
    if (!asset) return
    void submit(() => ({
      operation: "add", asset_id: asset.id,
      track_id: trackId || undefined,
      source_end_us: asset.kind === "image" ? 3_000_000 : undefined,
    }))
  }

  const tracks = state?.timeline.tracks ?? []
  const clips = tracks.flatMap((track) => track.clips)
  const selected = clips.find((clip) => clip.id === selectedId)
  const audioTracks = state?.timeline.audio?.tracks ?? []
  const audioSpan = audioTracks.reduce((length, track) => track.clips.reduce((end, clip) => Math.max(end, clip.timeline_start_us + audioLength(clip)), length), 0)
  const scenes = state?.timeline.scenes ?? []
  const sceneSpan = scenes.reduce((end, scene) => Math.max(end, scene.start_us + scene.duration_us), 0)
  const span = clips.reduce((maximum, clip) => Math.max(maximum, endTime(clip)), sceneSpan)
  const filename = (assetId: string) => assets.find(({ id }) => id === assetId)?.filename ?? "Imported clip"

  const addMedia = state && assets.length > 0 && (
            <form onSubmit={add} className="flex flex-wrap items-end gap-2">
              <label className="grid gap-1 text-xs">Media to add
                <select name="asset" className={inputClass} defaultValue="" required disabled={busy}>
                  <option value="">Select media</option>
                  {assets.map((asset) => (
                    <option key={asset.id} value={asset.id} disabled={asset.kind !== "image" && asset.duration_us === null}>
                      {asset.filename}
                    </option>
                  ))}
                </select>
              </label>
              {tracks.length > 1 && <label className="grid gap-1 text-xs">Track
                <select name="track" className={inputClass} disabled={busy}>
                  {tracks.map((track) => <option key={track.id} value={track.id}>{track.name}</option>)}
                </select>
              </label>}
              <Button disabled={busy}>Add to timeline</Button>
            </form>
          )

  const menu = document.getElementById("editor-actions")
  const outputControls = <>
    <select aria-label="Performance mode" value={mode} onChange={(event) => setMode(event.target.value as typeof mode)}>
      <option value="eco">Eco</option><option value="balanced">Balanced</option><option value="performance">Performance</option>
    </select>
    <Button size="sm" onClick={() => setPanel(showExport ? "director" : "export")} aria-expanded={showExport}><Download size={16}/>Export</Button>
  </>
  const history = <div className="editor-toolbar">
    <Button type="button" size="icon-sm" variant="ghost" aria-label="Undo" disabled={busy || !state?.can_undo} onClick={() => void submit(() => "undo")}><Undo2 size={16}/></Button>
    <Button type="button" size="icon-sm" variant="ghost" aria-label="Redo" disabled={busy || !state?.can_redo} onClick={() => void submit(() => "redo")}><Redo2 size={16}/></Button>
    <span className="save-state">{busy ? "Saving…" : state ? "Saved locally" : "Loading…"}</span>
    {outputControls}
  </div>

  const sourceAudio = clips.filter((clip) => assets.find(({ id }) => id === clip.asset_id)?.has_audio && !state?.timeline.audio?.detached.includes(clip.id))
  const overlays = [
    { name: "Source audio", style: "audio", blocks: sourceAudio.map((clip) => ({ start: clip.timeline_start_us, end: endTime(clip), label: filename(clip.asset_id), id: clip.id, elementId: clip.id })) },
    { name: "Captions", style: "caption", blocks: (state?.timeline.text ?? []).flatMap((text) => {
      const label = text.text
      if (!text.asset_id) return [{ start: text.start_us, end: text.end_us, label, id: text.id, elementId: text.id }]
      return clips.filter(({ asset_id }) => asset_id === text.asset_id).flatMap((clip) => {
        const start = Math.max(clip.source_start_us, text.start_us)
        const end = Math.min(clip.source_end_us, text.end_us)
        return start < end ? [{ start: clip.timeline_start_us + start - clip.source_start_us,
          end: clip.timeline_start_us + end - clip.source_start_us, label, id: text.id + clip.id, elementId: text.id }] : []
      })
    }) },
    { name: "Camera", style: "camera", blocks: (state?.timeline.camera ?? []).flatMap((effect) => {
      const clip = clips.find((item) => item.id === effect.clip_id)
      if (!clip) return []
      const start = Math.max(clip.source_start_us, effect.start_us)
      const end = Math.min(clip.source_end_us, effect.end_us)
      return start < end ? [{ start: clip.timeline_start_us + start - clip.source_start_us,
        end: clip.timeline_start_us + end - clip.source_start_us, label: effect.tracking ? "Subject tracking" : "Camera",
        id: effect.id, elementId: clip.id }] : []
    }) },
    { name: "Visual", style: "visual", blocks: clips.flatMap((clip) => {
      const visual = state?.timeline.visual
      if (!visual) return []
      const effects = visual.effects.filter((effect) => effect.clip_id === clip.id).flatMap((effect) => {
        const start = Math.max(clip.source_start_us, effect.start_us)
        const end = Math.min(clip.source_end_us, effect.end_us)
        return start < end ? [{ start: clip.timeline_start_us + start - clip.source_start_us,
          end: clip.timeline_start_us + end - clip.source_start_us,
          label: nameOf(effect.kind), id: effect.id, elementId: clip.id }] : []
      })
      if (effects.length) return effects
      const mask = visual.masks.some((item) => item.clip_id === clip.id)
      const grade = visual.grades.some((item) => item.clip_id === clip.id || item.clip_id == null)
      return mask || grade ? [{ start: clip.timeline_start_us, end: endTime(clip),
        label: mask ? "Subject mask" : "Colour grade", id: clip.id, elementId: clip.id }] : []
    }) },
    { name: "Motion graphics", style: "motion", blocks: (state?.timeline.motion ?? []).map((item) => ({
      start: item.start_us, end: item.end_us, label: item.properties.text || item.kind.replaceAll("_", " "), id: item.id, elementId: item.id,
    })) },
  ]
  const timelineDuration = overlays.reduce((maximum, { blocks }) =>
    blocks.reduce((end, block) => Math.max(end, block.end), maximum), Math.max(span, audioSpan))
  const timelineSpan = Math.max(1, timelineDuration)

  const overlayTools: Record<string, string> = { audio: "Audio", caption: "Typography", motion: "Motion", camera: "Camera", visual: "Visual" }
  const currentPreview = renderedPreview?.revision === state?.revision ? renderedPreview : undefined
  return <div className="editor-workspace">
    {menu ? createPortal(history, menu) : history}
    {library && <aside className="editor-library">
      <details className="manual-shortcuts" open={automation ? undefined : true}><summary>Manual tools</summary><nav className="library-shortcuts" aria-label="Editing tools">
        <Button variant="ghost" size="sm" onClick={openSkills}>Skills</Button>
        <Button variant="ghost" size="sm" onClick={openScenes}>Scenes</Button>
        <Button variant="ghost" size="sm" onClick={() => { setPanel("inspector", '[data-tool="Typography"]'); setTypographyOpen(true) }}>Captions</Button>
        <Button variant="ghost" size="sm" onClick={() => { setPanel("inspector", '[data-tool="Motion"]'); setMotionOpen(true) }}>Motion</Button>
        <Button variant="ghost" size="sm" onClick={() => { setPanel("inspector", '[data-tool="Audio"]'); setAudioOpen(true) }}>Audio</Button>
        <Button variant="ghost" size="sm" onClick={() => { setPanel("inspector", '[data-tool="Camera"]'); setCameraOpen(true) }}>Camera</Button>
      </nav></details>
      {library}
      {automation && addMedia ? <details className="manual-shortcuts"><summary>Add clips manually</summary>{addMedia}</details> : addMedia}
    </aside>}
    {currentPreview && seePreview ? <section className="program review-program" aria-label="Review preview">
      <div className="program-heading"><h2>Edited preview</h2><Button type="button" variant="outline" size="sm" onClick={() => setSeePreview(false)}>Timeline playback</Button></div>
      <video key={currentPreview.url} src={currentPreview.url} controls playsInline preload="metadata" aria-label="Edited preview video" />
    </section> :
      <ProgramPreview project={project} timeline={liveTimeline} clips={liveTimeline?.tracks[0]?.clips ?? []} canvasDisabled={saving||!!pending} changeCanvas={state ? edit=>{
        setError("")
        // Combine slider updates for the same target, preserving other pending clips.
        setFraming(current=>{
          const edits=current?.revision===state.revision?current.edits:[]
          return {revision:state.revision,edits:[...edits.filter(item=>item.clip_id!==edit.clip_id),edit]}
        })
      }:undefined} time={Math.min(time, Math.max(span, audioSpan))} span={Math.max(span, audioSpan)} setTime={setTime} playing={playing} setPlaying={setPlaying} revision={state?.revision} mode={mode} onReview={currentPreview ? () => { setPlaying(false); setSeePreview(true) } : undefined} />}

    <aside className="editor-inspector" ref={inspector}>
      <div className="inspector-tabs">
        <Button size="sm" aria-pressed={panel === "director"} variant="ghost" onClick={() => automation ? setPanel("director") : openDirector()}>AI Director</Button>
        <Button size="sm" aria-pressed={panel === "background"} variant="ghost" onClick={() => {setPanel("background");setSeePreview(false)}}>Background</Button>
        <Button size="sm" aria-pressed={panel === "scenes"} variant="ghost" onClick={openScenes}>Scenes</Button>
        <Button size="sm" aria-pressed={panel === "inspector"} variant="ghost" onClick={() => setPanel("inspector")}>{automation ? "Manual controls" : "Inspector"}</Button>
      </div>
      {panel === "background" && state && <EditorTemplates project={project} state={state} disabled={busy} save={setBusy}
        error={setError} update={next=>{setSeePreview(false);setState(current=>!current||next.revision>=current.revision?next:current)}}/>}
      {panel === "background" && state?.timeline.production && <ExportPanel projectId={id}
        revision={state.revision} enabled={!busy} mode={mode} preview label="Render template preview" />}
      {panel === "background" && state && <BackgroundEditor canvas={!!liveTimeline?.canvas} value={liveTimeline?.background} assets={assets} disabled={saving||!!nextFrame}
        change={value => {setSeePreview(false);setError("");draftBackground({revision:state.revision,value})}}/>}
      <div hidden={!showExport} className="export-controls">
        <h2>Preview and export</h2>
        {state&&<CanvasExports key={state.revision} project={id} revision={state.revision} {...projectCanvas(project,state.timeline)} disabled={busy||(!clips.length&&!sceneSpan)}/>}
        {state && !clips.length && !audioSpan && !sceneSpan && <p>Add a clip or scene to the timeline first.</p>}
        <ExportPanel visible={showExport} projectId={id} revision={state?.revision ?? 0} enabled={!!state && (clips.length > 0 || audioSpan > 0 || sceneSpan > 0) && !busy} mode={library ? mode : undefined} />
        <ExportPanel visible={showExport} projectId={id} revision={state?.revision ?? 0} enabled={!!state && (clips.length > 0 || audioSpan > 0 || sceneSpan > 0) && !busy} mode={library ? mode : undefined} preview />
      </div>
      <div hidden={panel !== "director"}>
        {automation && <AgentEdit project={project}
          revision={state?.revision}
          onPreview={(url, revision) => { setRenderedPreview({ url, revision }); setPlaying(false); setSeePreview(true) }}
          onEdited={() => setAttempt(current => current + 1)} />}
        {directorOpened ? <DirectorPanel project={project} mode={mode} onEdited={() => setAttempt((current) => current + 1)}>
          <SkillPanel project={project} state={state} onEdited={() => setAttempt((current) => current + 1)} />
        </DirectorPanel> : <div className="p-3"><Button size="sm" variant="outline" onClick={openDirector}>Open production sessions</Button></div>}
      </div>
      <div hidden={panel !== "scenes"}>{state && scenesOpened && <SceneEditor project={project} state={state} mode={mode} selectedId={sceneId}
        select={(id) => { setSceneId(id); const scene = scenes.find((item) => item.id === id); if (scene) { setPlaying(false); setSeePreview(false); setTime(scene.start_us) } }}
        onEdited={() => setAttempt((current) => current + 1)} />}</div>
      <div hidden={panel !== "inspector"} className="inspector-content">
        {!selected && !selectedOverlay && <p className="text-sm text-muted-foreground">Select a timeline clip to trim, split or move it.</p>}
        {selected && state && <ClipControls key={`${selected.id}:${state.revision}`} clip={selected} busy={busy} submit={(action) => void submit(action)} />}
      <details className="space-y-4 border-t pt-4" data-tool="Camera" open={cameraOpen} onToggle={(event) => setCameraOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Camera</summary>
        {cameraOpen && state && <CameraEditor key={selectedId} project={project} state={state} selectedId={selectedId} mode={mode}
          onEdited={(next) => setState((current) => !current || next.revision >= current.revision ? next : current)} />}
      </details>
      <details className="space-y-4 border-t pt-4" data-tool="Visual" open={visualOpen} onToggle={(event) => setVisualOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Visual</summary>
        {visualOpen && state && <VisualEditor key={selectedId + ":" + visualEffect} project={project} state={state}
          selectedId={selectedId} effectId={visualEffect} mode={mode}
          onEdited={(next) => setState((current) => !current || next.revision >= current.revision ? next : current)} />}
      </details>
      <details className="space-y-4 border-t pt-4" data-tool="Audio" open={audioOpen} onToggle={(event) => setAudioOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Audio</summary>
        {audioOpen && state && <AudioEditor project={project} state={state} time={time} mode={mode}
          selectedClipId={audioSelection?.clipId} selectedTrackId={audioSelection?.trackId} selectedVideoId={selectedId}
          importAudio={importAudio} onEdited={(next) => setState((current) => !current || next.revision >= current.revision ? next : current)} />}
      </details>
      <details className="space-y-4 border-t pt-4" data-tool="Typography" open={typographyOpen} onToggle={(event) => setTypographyOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Typography</summary>
        {typographyOpen && <TypographyEditor key={selectedOverlay?.type === "caption" ? selectedOverlay.id : undefined} initialSelection={selectedOverlay?.type === "caption" ? selectedOverlay.id : undefined} project={project} span={span} revision={state?.revision} onEdited={() => setAttempt((current) => current + 1)} />}
      </details>
      <details className="space-y-4 border-t pt-4" data-tool="Motion" open={motionOpen} onToggle={(event) => setMotionOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold">Motion</summary>
        {motionOpen && <MotionEditor key={selectedOverlay?.type === "motion" ? selectedOverlay.id : undefined} initialSelection={selectedOverlay?.type === "motion" ? selectedOverlay.id : undefined} project={project} timeline={state?.timeline} span={span} revision={state?.revision} onEdited={() => setAttempt((current) => current + 1)} />}
      </details>

      </div>
    </aside>
    <section aria-labelledby="timeline-heading" className="timeline">
      <div className="timeline-header"><h2 id="timeline-heading">Timeline</h2><label>Zoom <input aria-label="Timeline zoom" type="range" min={1} max={5} value={zoom} onChange={(event) => setZoom(Number(event.target.value))}/></label></div>
      {error && <div className="flex flex-wrap items-center gap-3 px-3">
        <p role="alert" className="text-sm text-destructive">{error}</p>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => { setState(null); setError(""); setAttempt((current) => current + 1) }}>Reload timeline</Button>
      </div>}
      {!state && !error && <p className="px-3 text-sm text-muted-foreground">Loading timeline…</p>}
      {!library && addMedia}
      <div className="timeline-scroll">
        <div className="timeline-grid" style={{ width: zoom * 100 + "%" }}>
          <div className="timeline-row"><span>Time</span><div className="time-ruler">
            {(timelineDuration ? [0, 1, 2, 3, 4] : [0]).map((tick) => <span key={tick}>{seconds(Math.round(timelineDuration * tick / 4))} s</span>)}
            <input aria-label="Timeline playhead" disabled={!timelineDuration} type="range" min={0} max={timelineSpan} value={Math.min(time, timelineSpan)} onChange={(event) => { setPlaying(false); setSeePreview(false); setTime(Number(event.target.value)) }} />
          </div></div>
          {tracks.length === 0 && !scenes.length && <div className="timeline-row"><span>Video</span><button type="button" className="text-left px-2" onClick={openScenes}>Add media or create a scene</button></div>}
          {!!scenes.length && <div className="timeline-row"><span>Scenes</span><div className="track-blocks">
            {scenes.map((scene) => <button type="button" className="overlay-block track-scene" key={scene.id} aria-pressed={sceneId === scene.id}
              style={{ left: 100 * scene.start_us / timelineSpan + "%", width: 100 * scene.duration_us / timelineSpan + "%" }}
              onClick={() => { setPlaying(false); setSeePreview(false); setTime(scene.start_us); setSceneId(scene.id); openScenes() }}>{scene.name}</button>)}
            <i className="track-playhead" style={{ left: Math.min(time / timelineSpan, 1) * 100 + "%" }} />
          </div></div>}
          {tracks.map((track) => <div className="timeline-row" key={track.id}>
            <span>{track.name}</span>
            <div className="track-blocks" onDragOver={(event) => {
              if (event.dataTransfer.types.includes("application/x-reelio-clip")) event.preventDefault()
            }} onDrop={(event) => {
              const clip = track.clips.find(({ id }) => id === event.dataTransfer.getData("application/x-reelio-clip"))
              if (!clip) return
              event.preventDefault()
              const rect = event.currentTarget.getBoundingClientRect()
              const position = Math.round((event.clientX - rect.left) / rect.width * timelineSpan)
              void submit(() => ({ operation: "move", clip_id: clip.id, timeline_start_us: Math.max(0, position) }))
            }}>
                      {track.clips.map((clip) => (
                        <button
                          key={clip.id}
                          type="button"
                          aria-pressed={selectedId === clip.id}
                          aria-label={`${filename(clip.asset_id)} at ${seconds(clip.timeline_start_us)} seconds on ${track.name}`}
                          title={filename(clip.asset_id)}
                          onClick={() => { setPlaying(false); setSeePreview(false); setTime(clip.timeline_start_us); setSelectedId(clip.id); setSelectedOverlay(null); setAudioSelection(undefined); setPanel("inspector") }}
                          draggable={!busy}
                          onDragStart={(event) => {
                            event.dataTransfer.setData("application/x-reelio-clip", clip.id)
                            event.dataTransfer.effectAllowed = "move"
                          }}
                          className="absolute inset-y-1 truncate rounded-sm bg-primary/30 px-1 text-left text-xs aria-pressed:bg-primary aria-pressed:text-primary-foreground focus-visible:z-10"
                          style={{ left: `${100 * clip.timeline_start_us / timelineSpan}%`, width: `${100 * duration(clip) / timelineSpan}%` }}
                        >{filename(clip.asset_id)}</button>
                      ))}

              <i className="track-playhead" style={{ left: Math.min(time / timelineSpan, 1) * 100 + "%" }} />
            </div>
          </div>)}
          {audioTracks.map((track) => <div className="timeline-row" key={track.id}>
            <button type="button" className="audio-track-name" onClick={() => {
              setAudioSelection({ trackId: track.id }); setSelectedId(""); setAudioOpen(true); setPanel("inspector", '[data-tool="Audio"]')
            }}>{track.name}{track.mute ? " · Muted" : track.solo ? " · Solo" : ""}</button>
            <div className="track-blocks">
              {track.clips.map((clip) => <button type="button" key={clip.id} className="overlay-block track-audio"
                aria-pressed={audioSelection?.clipId === clip.id}
                style={{ left: clip.timeline_start_us / timelineSpan * 100 + "%", width: audioLength(clip) / timelineSpan * 100 + "%" }}
                onClick={() => {
                  setPlaying(false); setSeePreview(false); setTime(clip.timeline_start_us); setSelectedId("")
                  setAudioSelection({ trackId: track.id, clipId: clip.id }); setAudioOpen(true); setPanel("inspector", '[data-tool="Audio"]')
                }}>{clip.asset_id ? filename(clip.asset_id) : clip.sound}</button>)}
              <i className="track-playhead" style={{ left: Math.min(time / timelineSpan, 1) * 100 + "%" }} />
            </div>
          </div>)}
          {overlays.filter(({ blocks }) => blocks.length).map(({ name, style, blocks }) => <div className="timeline-row" key={name}><span>{name}</span>
            <div className="track-blocks">{blocks.map(({ start, end, label, id, elementId }) => <button type="button" className={`overlay-block track-${style}`} key={id} title={label}
              style={{ left: start / timelineSpan * 100 + "%", width: (end - start) / timelineSpan * 100 + "%" }} onClick={() => {
                setPlaying(false)
                setSeePreview(false)
                setTime(start)
                setPanel("inspector", `[data-tool="${overlayTools[style]}"]`)
                if (style === "audio") {
                  setSelectedId(elementId)
                  setAudioSelection(undefined)
                  setAudioOpen(true)
                  setSelectedOverlay(null)
                } else if (style === "camera") {
                  setSelectedId(elementId)
                  setSelectedOverlay(null)
                  setCameraOpen(true)
                } else if (style === "visual") {
                  setSelectedId(elementId)
                  setSelectedOverlay(null)
                  setVisualEffect(id)
                  setVisualOpen(true)
                } else if (style === "caption" || style === "motion") {
                  setSelectedId("")
                  setSelectedOverlay({ id: elementId, type: style })
                  setTypographyOpen(style === "caption")
                  setMotionOpen(style === "motion")
                }
              }}>{label}</button>)}
              <i className="track-playhead" style={{ left: Math.min(time / timelineSpan, 1) * 100 + "%" }} />
            </div>
          </div>)}
        </div>
      </div>
    </section>
  </div>
}
