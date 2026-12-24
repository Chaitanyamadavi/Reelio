import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { Scissors, Play, Film } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  clippingRequest, clippingSend, transcriptCues,
  type Analysis, type Batch, type Candidate, type Candidates, type Cue, type Page, type Short, type Style, type StyleEntry,
} from "@/lib/clipping"
import { assetUrl, exportStatus, exportVideoUrl, type ExportStatus, type Project } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"
import ShortDuration from "./ShortDuration"
import TemplateGallery from "./TemplateGallery"

const control = "w-full min-w-0 rounded-md border bg-background px-2 py-1.5 text-sm"
const presets = [["podcast", "Podcast"], ["interview", "Interview"], ["gaming", "Gaming stream"], ["education", "Education"], ["product", "Product demo"]]
const active = (status?: string) => status === "queued" || status === "running"
const textOf = (error: unknown) => error instanceof Error ? error.message : "The clipping request failed."

function Field({ name, children }: {name: string; children: ReactNode}) {
  return <label className="grid gap-1 text-xs">{name}{children}</label>
}

function HighlightPlayer({ project, candidate }: {project: Project; candidate: Candidate}) {
  const player = useRef<HTMLMediaElement>(null)
  const source = project.assets.find((asset) => asset.id === candidate.asset_id)
  const start = candidate.start_us / 1_000_000
  const end = candidate.end_us / 1_000_000
  const media = {
    src: assetUrl(project.id, candidate.asset_id), controls: true, preload: "metadata" as const,
    onLoadedMetadata: () => { if (player.current) player.current.currentTime = start },
    onPlay: () => { if (player.current && (player.current.currentTime < start || player.current.currentTime >= end)) player.current.currentTime = start },
    onTimeUpdate: () => { if (player.current && !player.current.paused && player.current.currentTime >= end) player.current.pause() },
  }
  return <section className="clipping-card" aria-label="Candidate source preview">
    {source?.kind === "audio" ? <audio {...media} ref={(node) => { player.current = node }} className="w-full" />
      : <video {...media} ref={(node) => { player.current = node }} playsInline />}
    <p>{source?.filename} · {seconds(candidate.start_us)}–{seconds(candidate.end_us)} s</p>
  </section>
}

function TranscriptPanel({ project, analysis }: {project: Project; analysis: Analysis}) {
  const [query, setQuery] = useState("")
  const [asset, setAsset] = useState("")
  const [cues, setCues] = useState<Page<Cue> | null>(null)
  const [error, setError] = useState("")
  async function search(offset = 0) {
    const params = new URLSearchParams({q: query, offset: String(offset), limit: "12"})
    if (asset) params.set("asset_id", asset)
    try { setCues(await clippingRequest<Page<Cue>>(project.id, `/analyses/${analysis.id}/transcript?${params}`)); setError("") }
    catch (error) { setError(textOf(error)) }
  }
  return <details className="clipping-card">
    <summary>Search transcript</summary>
    <form className="clipping-row" onSubmit={(event) => { event.preventDefault(); void search() }}>
      <input aria-label="Search transcript" className={control} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search words or phrases" maxLength={120} />
      <select aria-label="Filter transcript by recording" className={control} value={asset} onChange={(event) => setAsset(event.target.value)}>
        <option value="">All recordings</option>
        {project.assets.filter((item) => item.has_audio).map((item) => <option key={item.id} value={item.id}>{item.filename}</option>)}
      </select>
      <Button size="sm">Find segments</Button>
    </form>
    {cues && <ul className="clipping-cues">{cues.items.map(({asset_id, cue}) => <li key={asset_id + ":" + cue.start_us + ":" + cue.text}>
      <small>{project.assets.find(({ id }) => id === asset_id)?.filename} · {seconds(cue.start_us)} s</small>
      <p>{cue.text}</p>
    </li>)}</ul>}
    {cues?.items.length === 0 && <p>No matching transcript segments.</p>}
    {cues?.next_offset != null && <Button size="sm" variant="outline" onClick={() => void search(cues.next_offset!)}>Next segments</Button>}
    {error && <p role="alert" className="text-destructive">{error}</p>}
  </details>
}

function Inputs({ project, message }: {project: Project; message: (text: string) => void}) {
  const [busy, setBusy] = useState(false)
  async function attach(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const file = form.get("transcript")
    const logs = form.get("chat")
    const asset_id = form.get("recording")
    setBusy(true)
    try {
      let count = 0
      if (file instanceof File && file.size) {
        if (file.size > 16 * 1024 * 1024) throw new Error("Choose a transcript file under 16 MiB.")
        const {count: cues} = await clippingSend<{count: number}>(project.id, "/inputs/transcript", {asset_id, cues: transcriptCues(file.name, await file.text())}, "PUT")
        count += cues
      }
      if (logs instanceof File && logs.size) {
        if (logs.size > 16 * 1024 * 1024) throw new Error("Choose a chat file under 16 MiB.")
        const data = JSON.parse(await logs.text())
        const {count: events} = await clippingSend<{count: number}>(project.id, "/inputs/chat", {asset_id, events: Array.isArray(data) ? data : data.events}, "PUT")
        count += events
      }
      message(count ? `${count} transcript cues or chat entries saved for the next analysis.` : "Choose a transcript or chat file.")
    } catch (error) { message(textOf(error)) }
    finally { setBusy(false) }
  }
  return <details className="clipping-card">
    <summary>Import transcript or chat</summary>
    <form className="grid gap-2" onSubmit={(event) => void attach(event)}>
      <Field name="Recording segment"><select className={control} name="recording" required>
        <option value="">Select a recording</option>
        {project.assets.filter((item) => item.kind !== "image" && item.duration_us).map((item) => <option key={item.id} value={item.id}>{item.filename}</option>)}
      </select></Field>
      <Field name="Timed transcript"><input className={control} name="transcript" type="file" accept=".json,.srt,.vtt" /></Field>
      <Field name="Chat activity JSON"><input className={control} name="chat" type="file" accept=".json" /></Field>
      <p>Use source-relative timestamps. Chat entries use <code>time_us</code> and an optional <code>count</code>.</p>
      <Button disabled={busy} size="sm" variant="secondary">Attach to recording</Button>
    </form>
  </details>
}

function CandidateCard({ project, candidate, selected, choose, preview, update }: {
  project: Project; candidate: Candidate; selected: boolean; choose: () => void; preview: () => void
  update: (asset: Candidate, start_us: number, end_us: number) => void
}) {
  const [error, setError] = useState("")
  return <article className="clipping-card">
    <div className="clipping-card-heading">
      <label><input type="checkbox" checked={selected} onChange={choose} /> Include short</label>
      <strong title="Local heuristic score">{Math.round(candidate.score * 100)} / 100</strong>
    </div>
    <h3>{candidate.recommendation?.title || candidate.excerpt.split(/(?<=[.!?])\s/)[0]?.slice(0, 95) || "Activity highlight"}</h3>
    <small>{project.assets.find(({id}) => id === candidate.asset_id)?.filename} · {seconds(candidate.start_us)}–{seconds(candidate.end_us)} s</small>
    {candidate.recommendation && <p>{candidate.recommendation.source === "external_agent" ? "Agent recommendation" : "Editorial recommendation"}
      {candidate.recommendation.rank && ` · rank ${candidate.recommendation.rank}`}</p>}
    <ul>{candidate.explanations.slice(0, 3).map((reason) => <li key={reason}>{reason}</li>)}</ul>
    <Button size="sm" variant="outline" onClick={preview}><Play size={13} /> Preview source</Button>
    <details><summary>Scoring and boundaries</summary>
      <dl className="clipping-score">{Object.entries(candidate.components).map(([component, value]) =>
        <div key={component}><dt>{component}</dt><dd>{Math.round(value * 100)}</dd></div>)}</dl>
      <form className="clipping-row" key={`${candidate.start_us}:${candidate.end_us}`} onSubmit={(event) => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        try { update(candidate, timestamp(form, "start"), timestamp(form, "end")); setError("") }
        catch (error) { setError(textOf(error)) }
      }}>
        <Field name="Source start (s)"><input className={control} name="start" inputMode="decimal" defaultValue={seconds(candidate.start_us)} required /></Field>
        <Field name="Source end (s)"><input className={control} name="end" inputMode="decimal" defaultValue={seconds(candidate.end_us)} required /></Field>
        <Button size="sm" variant="secondary">Save range</Button>
      </form>
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </details>
  </article>
}

export default function ClippingWorkspace({ project, library, openProject }: {
  project: Project; library: ReactNode; openProject: (id: string) => void
}) {
  const [analysis, setAnalysis] = useState<Analysis>()
  const [history, setHistory] = useState<Analysis[]>([])
  const [page, setPage] = useState<Candidates>()
  const [selected, setSelected] = useState<string[]>([])
  const [sourcePreview, setSourcePreview] = useState<Candidate>()
  const [styles, setStyles] = useState<StyleEntry[]>([])
  const [styleId, setStyleId] = useState("clean-podcast")
  const [styleOverride, setStyleOverride] = useState<Style>()
  const [speech, setSpeech] = useState("local")
  const [content, setContent] = useState("podcast")
  const [mode, setMode] = useState("eco")
  const [topics, setTopics] = useState("")
  const [duration, setDuration] = useState("30")
  const [limit, setLimit] = useState(9)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState("")
  const [error, setError] = useState("")
  const [agent, setAgent] = useState(false)
  const [shorts, setShorts] = useState<Short[]>([])
  const [exportIds, setExportIds] = useState<string[]>([])
  const [shortPreview, setShortPreview] = useState<{id: string; job: ExportStatus}>()
  const [batch, setBatch] = useState<Batch>()
  const [past, setPast] = useState<Batch[]>([])
  const id = project.id
  const recordings = project.assets.filter((asset) => asset.kind !== "image" && asset.duration_us)
  const analysisId = analysis?.id
  const acceptedStyle = styleOverride ?? styles.find(({id}) => id === styleId)?.style

  function chooseStyle(identifier: string) {
    setStyleId(identifier)
    setStyleOverride(undefined)
    const style = styles.find(({ id }) => id === identifier)?.style
    if (style) setDuration(String(style.target_duration_us / 1_000_000))
  }

  function report(failure: unknown) { setError(textOf(failure)) }
  async function act(task: () => Promise<void>) {
    if (busy) return
    setError("")
    setNotice("")
    setBusy(true)
    try { await task() }
    catch (error) { report(error) }
    finally { setBusy(false) }
  }
  useEffect(() => {
    const controller = new AbortController()
    const signal = controller.signal
    void Promise.all([
      clippingRequest<Page<Analysis>>(id, "/analyses", {signal}),
      clippingRequest<StyleEntry[]>(id, "/styles", {signal}),
      clippingRequest<Page<Batch>>(id, "/batches", {signal}),
      clippingRequest<Page<Short>>(id, "/shorts?limit=100", {signal}),
    ]).then(([runs, catalogue, batches, generated]) => {
      if (signal.aborted) return
      setHistory(runs.items)
      setAnalysis(runs.items[0])
      setStyles(catalogue)
      setShorts(generated.items)
      setPast(batches.items)
      setBatch(batches.items[0])
    }).catch((error) => { if (!signal.aborted) setError(textOf(error)) })
    return () => controller.abort()
  }, [id])
  useEffect(() => {
    if (!analysisId) return
    const controller = new AbortController()
    void clippingRequest<Candidates>(id, `/analyses/${analysisId}/candidates?limit=100&agent_order=${agent}`, {signal: controller.signal})
      .then((items) => {
        if (controller.signal.aborted) return
        setPage(items)
        setSelected(items.items.filter((item) => item.selected).map(({id}) => id))
      }).catch((error) => { if (!controller.signal.aborted) setError(textOf(error)) })
    return () => controller.abort()
  }, [id, analysisId, agent])

  const runActive = active(analysis?.status)
  const batchId = batch?.id
  const batchActive = batch?.items.some(({status}) => active(status)) ?? false
  const previewId = shortPreview?.job.id
  const childId = shortPreview?.id
  const previewActive = active(shortPreview?.job.status)
  useEffect(() => {
    const controller = new AbortController()
    if (!runActive && !batchActive && !previewActive) return
    let timer: number
    async function poll() {
      try {
        const [run, exported, preview] = await Promise.all([
          runActive && analysisId ? clippingRequest<Analysis>(id, `/analyses/${analysisId}`, {signal: controller.signal}) : null,
          batchActive && batchId ? clippingRequest<Batch>(id, `/batches/${batchId}`, {signal: controller.signal}) : null,
          previewActive && previewId && childId ? exportStatus(childId, previewId, controller.signal) : null,
        ])
        if (controller.signal.aborted) return
        if (run) {
          setAnalysis(run)
          setHistory((runs) => runs.map((item) => item.id === run.id ? run : item))
        }
        if (exported) setBatch(exported)
        if (preview && childId) setShortPreview({id: childId, job: preview})
      } catch (error) {
        if (!controller.signal.aborted) setError(textOf(error))
      }
      if (!controller.signal.aborted) timer = window.setTimeout(() => void poll(), 900)
    }
    timer = window.setTimeout(() => void poll(), 900)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [id, analysisId, runActive, batchId, batchActive, previewId, childId, previewActive])

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    await act(async () => {
      const asset_ids = form.getAll("asset")
      if (!asset_ids.length) throw new Error("Choose at least one recording.")
      const started = await clippingSend<Analysis>(id, "/analyses", {
        asset_ids, content, mode, speech, faces: form.has("faces"), request_id: crypto.randomUUID(),
        transcription: {model: form.get("model") || "tiny", allow_download: form.has("download")},
      })
      setSourcePreview(undefined)
      setPage(undefined)
      setAnalysis(started)
      setHistory((runs) => [started, ...runs.filter(({id}) => id !== started.id)])
    })
  }
  const getPage = () => clippingRequest<Candidates>(id, `/analyses/${analysisId}/candidates?limit=100&agent_order=${agent}`)
  function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void act(async () => {
      if (!analysisId) return
      const mark = form.get("mark") ? [{asset_id: form.get("markAsset"), time_us: timestamp(form, "mark")}] : []
      if (mark.length && !mark[0].asset_id) throw new Error("Choose a recording for the marked time.")
      await clippingSend<Candidates>(id, `/analyses/${analysisId}/candidates/generate`, {
        revision: page?.revision ?? analysis?.candidate_revision ?? 0,
        duration_us: Math.round(Number(duration) * 1_000_000), limit, content, topics: topics.split(",").map((topic) => topic.trim()).filter(Boolean), marks: mark,
      })
      const updated = await getPage()
      setPage(updated)
      setSelected(updated.items.filter(({selected}) => selected).map(({id}) => id))
      if (!updated.items.length) setNotice("No highlight scored enough activity in the saved chunks.")
    })
  }
  function update(candidate: Candidate, start_us: number, end_us: number) {
    void act(async () => {
      await clippingSend<Candidate>(id, `/analyses/${analysisId}/candidates/${candidate.id}`, {revision: page?.revision ?? 0, start_us, end_us}, "PUT")
      setPage(await getPage())
      if (sourcePreview?.id === candidate.id) setSourcePreview({...candidate, start_us, end_us})
    })
  }
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void act(async () => {
      if (!analysisId || !page) return
      let revision = page.revision
      const previous = page.items.filter((item) => item.selected).map((item) => item.id)
      if (previous.length !== selected.length || selected.some((id) => !previous.includes(id))) {
        const saved = await clippingSend<Candidates>(id, `/analyses/${analysisId}/candidates/select`, {revision, ids: selected})
        revision = saved.revision
        setPage(await getPage())
      }
      const result = await clippingSend<{items: {short: Short | null; error: string | null; warning?: string | null; beat_aligned_cuts?: number | null; broll_placements?: number | null}[]}>(id, `/analyses/${analysisId}/shorts`, {
        revision, candidate_ids: selected, style_id: styleId, style: styleOverride,
        output: {target: form.get("target"), width: Number(form.get("width")), fps: Number(form.get("fps")), thumbnail: form.has("thumbnail")},
        use_recommendation_style: form.has("agentStyle"), title: form.get("title") || "", closing: form.get("closing") || "",
        hook: form.get("hook") || "", music_id: form.get("music") || undefined, image_id: form.get("image") || undefined,
        beat_sync: form.has("beatSync"), broll_ids: form.getAll("broll"),
      })
      setShorts((current) => [...current.filter((old) => !result.items.some(({short}) => short?.project_id === old.project_id)),
        ...result.items.flatMap(({short}) => short ? [short] : [])])
      setExportIds(result.items.flatMap(({short}) => short ? [short.project_id] : []))
      const failures = result.items.flatMap(({error}) => error ? [error] : [])
      if (failures.length) setError(failures.join(" "))
      const warnings = [...new Set(result.items.flatMap(({warning}) => warning ? [warning] : []))]
      const aligned = result.items.reduce((count, item) => count + (item.beat_aligned_cuts ?? 0), 0)
      const inserted = result.items.reduce((count, item) => count + (item.broll_placements ?? 0), 0)
      setNotice([`Created ${result.items.filter(({short}) => short).length} editable short projects.`,
        aligned > 0 && `Aligned ${aligned} cuts to music.`, inserted > 0 && `Inserted ${inserted} B-roll shots.`, ...warnings].filter(Boolean).join(" "))
    })
  }
  function batchAction(path: string, project_id?: string) {
    void act(async () => {
      if (batch) setBatch(await clippingSend<Batch>(id, `/batches/${batch.id}/${path}`, {project_id}))
    })
  }

  return <div className="clipping-workspace">
    <aside className="editor-library">{library}</aside>
    <main className="clipping-main">
      <header className="clipping-header"><h2><Scissors size={19} /> Intelligent clipping</h2>
        <label><input type="checkbox" checked={agent} onChange={(event) => setAgent(event.target.checked)} /> Agent-assisted review</label>
      </header>
      {agent && <p>Give your MCP agent project <code>{id}</code>{analysisId ? <> and analysis <code>{analysisId}</code></> : null}. Agent recommendations appear alongside local scores.</p>}
      {!agent && <p>Local analysis and editing presets</p>}
      {error && <p role="alert" className="clipping-error">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <section className="clipping-card">
        <h3>Analyze recordings</h3>
        <form onSubmit={(event) => void start(event)} className="grid gap-3">
          <fieldset disabled={busy || runActive} className="grid gap-3">
            <div className="clipping-recordings">
              {recordings.map((asset, index) => <label key={asset.id}>
                <input type="checkbox" name="asset" value={asset.id} defaultChecked={index === 0} /> {asset.filename}
                <small> · {seconds(asset.duration_us ?? 0)} s</small>
              </label>)}
              {!recordings.length && <p>Import a recording from the media library.</p>}
            </div>
            <div className="clipping-row">
              <Field name="Content type"><select className={control} value={content} onChange={(event) => setContent(event.target.value)}>
                {presets.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></Field>
              <Field name="Speech"><select className={control} value={speech} onChange={(event) => setSpeech(event.target.value)}>
                <option value="local">Local transcription</option><option value="provided">Attached transcripts</option><option value="none">Activity only</option>
              </select></Field>
              <Field name="Resource mode"><select className={control} value={mode} onChange={(event) => setMode(event.target.value)}>
                <option value="eco">Eco</option><option value="balanced">Balanced</option><option value="performance">Performance</option>
              </select></Field>
            </div>
            <details><summary>Analysis options</summary>
              <label className="block"><input type="checkbox" name="faces" /> Sample face presence with OpenCV</label>
              {speech === "local" && <div className="clipping-row"><Field name="Local model"><select name="model" className={control}><option value="tiny">Tiny</option><option value="base">Base</option><option value="small">Small</option></select></Field>
                <label><input type="checkbox" name="download" /> Allow first-time model download</label></div>}
            </details>
            <Button size="sm" disabled={!recordings.length}>Start analysis</Button>
          </fieldset>
        </form>
        {history.length > 0 && <Field name="Saved analyses"><select className={control} value={analysisId}
          onChange={(event) => {setAnalysis(history.find(({id}) => id === event.target.value)); setPage(undefined); setSourcePreview(undefined); setSelected([])}}>
          {history.map((item) => <option key={item.id} value={item.id}>{item.stage} · {item.completed_chunks}/{item.total_chunks} chunks · {item.id.slice(0, 8)}</option>)}
        </select></Field>}
        {analysis && <div className="grid gap-2">
          <p role="status">{analysis.stage} · {analysis.completed_chunks}/{analysis.total_chunks} chunks</p>
          <progress value={analysis.progress} max={100} />
          {analysis.error && <p role="alert" className="text-destructive">{analysis.error}</p>}
          <div className="flex gap-2">
            {runActive && <Button size="sm" variant="outline" onClick={() => void act(async () => setAnalysis(await clippingSend(id, `/analyses/${analysis.id}/cancel`, {})))}>Cancel analysis</Button>}
            {["failed", "interrupted", "cancelled"].includes(analysis.status) && <Button size="sm" variant="outline" onClick={() => void act(async () => setAnalysis(await clippingSend(id, `/analyses/${analysis.id}/resume`, {})))}>Resume analysis</Button>}
          </div>
        </div>}
      </section>
      <TemplateGallery styles={styles} selected={styleId} onSelect={chooseStyle} />
      <Inputs project={project} message={setNotice} />

      {analysis && <>
        <TranscriptPanel key={analysis.id} project={project} analysis={analysis} />
        {agent && <Button type="button" size="sm" variant="outline" onClick={() => void act(async () => {
          const refreshed = await getPage()
          setPage(refreshed)
          setSelected(refreshed.items.filter((item) => item.selected).map((item) => item.id))
        })}>Refresh agent review</Button>}
        <section className="clipping-card">
          <h3>Find highlights</h3>
          <form onSubmit={generate} className="grid gap-2">
            <div className="clipping-row">
              <Field name="Target duration (s)"><input list="clipping-durations" className={control} type="number" min={3} max={180} value={duration} onChange={(event) => setDuration(event.target.value)} required /></Field>
              <datalist id="clipping-durations"><option value="15" /><option value="30" /><option value="60" /><option value="90" /></datalist>
              <Field name="Candidate count"><input className={control} type="number" min={1} max={40} value={limit} onChange={(event) => setLimit(Number(event.target.value))} required /></Field>
              <Field name="Topics (comma-separated)"><input className={control} value={topics} onChange={(event) => setTopics(event.target.value)} /></Field>
            </div>
            <details><summary>Mark a source time</summary><div className="clipping-row">
              <Field name="Recording"><select name="markAsset" className={control}><option value="">Choose recording</option>
                {recordings.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}</select></Field>
              <Field name="Marked time (s)"><input className={control} name="mark" inputMode="decimal" /></Field>
            </div></details>
            <Button size="sm" disabled={busy || analysis.completed_chunks === 0}>Rank candidates</Button>
          </form>
        </section>
        {sourcePreview && <HighlightPlayer key={sourcePreview.id} project={project} candidate={sourcePreview} />}
        {page?.items.length ? <section className="clipping-grid" aria-label="Candidate highlights">
          {page.items.map((candidate) => <CandidateCard key={candidate.id} project={project} candidate={candidate}
            selected={selected.includes(candidate.id)} choose={() => setSelected((previous) => previous.includes(candidate.id)
              ? previous.filter((id) => id !== candidate.id) : [...previous, candidate.id])}
            preview={() => setSourcePreview(candidate)} update={update} />)}
        </section> : null}
      </>}

      {!!page?.items.length && <section className="clipping-card">
        <h3>Build editable shorts</h3>
        <form className="grid gap-2" onSubmit={create}>
          <div className="clipping-row">
            <Field name="Editing style"><select className={control} value={styleId} onChange={(event) => chooseStyle(event.target.value)}>
              {styles.map(({id, style}) => <option key={id} value={id}>{style.name}</option>)}
            </select></Field>
            <Field name="Platform preset"><select name="target" className={control}><option value="custom">Custom vertical</option>
              <option value="youtube-shorts">YouTube Shorts</option><option value="instagram-reels">Instagram Reels</option><option value="tiktok">TikTok</option></select></Field>
            <Field name="Output width"><select className={control} name="width" defaultValue="1080">
              <option value="360">360 × 640</option><option value="540">540 × 960</option><option value="720">720 × 1280</option><option value="1080">1080 × 1920</option>
            </select></Field>
            <Field name="Frame rate"><select className={control} name="fps" defaultValue="30"><option>24</option><option>25</option><option>30</option><option>60</option></select></Field>
          </div>
          {acceptedStyle && <details><summary>Customize editing style</summary>
            <div className="clipping-row">
              <Field name="Saved style name"><input className={control} value={acceptedStyle.name} maxLength={120}
                onChange={(event) => setStyleOverride({...acceptedStyle, name: event.target.value})}/></Field>
              <Field name="Pacing"><select className={control} value={acceptedStyle.cut} onChange={(event) => setStyleOverride({...acceptedStyle, cut: event.target.value})}>
                <option value="off">Preserve source</option><option value="edges">Trim silence at edges</option>
                <option value="pauses">Shorten longer pauses</option><option value="shots">Separate sampled shots</option><option value="fillers">Pauses and isolated fillers</option>
              </select></Field>
              <Field name="Framing"><select className={control} value={acceptedStyle.camera} onChange={(event) => setStyleOverride({...acceptedStyle, camera: event.target.value})}>
                <option value="fit">Fit frame</option><option value="center">Centered crop</option><option value="face">Sampled face focus</option>
              </select></Field>
              <Field name="Caption style"><select className={control} value={acceptedStyle.captions ?? ""} onChange={(event) => setStyleOverride({...acceptedStyle, captions: event.target.value || null})}>
                <option value="">None</option><option>minimal</option><option>cinematic</option><option>bold</option><option>podcast</option><option>keyword_highlight</option><option>karaoke</option>
              </select></Field>
            </div>
            <div className="clipping-row">
              <Field name="Camera intensity"><input type="range" min="0" max="1" step="any" value={acceptedStyle.camera_intensity} onChange={(event) => setStyleOverride({...acceptedStyle, camera_intensity: Number(event.target.value)})} /></Field>
              <Field name="Motion intensity"><input type="range" min="0" max="1" step="any" value={acceptedStyle.motion_intensity} onChange={(event) => setStyleOverride({...acceptedStyle, motion_intensity: Number(event.target.value)})} /></Field>
              <Field name="Caption height (%)"><input type="range" min="55" max="88" value={acceptedStyle.caption_y}
                onChange={(event) => setStyleOverride({...acceptedStyle, caption_y: Number(event.target.value)})} /></Field>
              <Field name="Colour treatment"><select className={control} value={acceptedStyle.grade ?? ""} onChange={(event) => setStyleOverride({
                ...acceptedStyle, grade: event.target.value || null,
              })}>
                <option value="">Style default</option><option value="natural">Natural</option><option value="cinematic">Cinematic</option>
                <option value="warm-film">Warm film</option><option value="clean-product">Clean product</option><option value="monochrome">Monochrome</option><option value="silver-print">Silver print</option>
              </select></Field>
              {(["opening", "closing", "normalize", "denoise", "background_blur", "behind_subject", "transitions", "sound_effects"] as const).map((option) =>
                <label key={option}><input type="checkbox" checked={acceptedStyle[option]}
                  onChange={(event) => setStyleOverride({...acceptedStyle, [option]: event.target.checked})} /> {option.replaceAll("_", " ")}</label>)}
            </div>
            <Button size="sm" type="button" variant="outline" disabled={busy || !acceptedStyle.name.trim()} onClick={() => void act(async () => {
              const styleKey = crypto.randomUUID()
              const saved = await clippingSend<StyleEntry>(id, `/styles/${styleKey}`, acceptedStyle, "PUT")
              setStyles((current) => [...current, saved]); setStyleId(saved.id); setStyleOverride(undefined)
            })}>Save custom style</Button>
          </details>}
          <div className="clipping-row">
            <Field name="Opening hook"><input className={control} name="hook" maxLength={180} placeholder="Optional headline" /></Field>
            <Field name="Music"><select className={control} name="music"><option value="">No background music</option>
              {project.assets.filter((asset) => asset.kind === "audio").map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}</select></Field>
            <Field name="Supporting artwork"><select className={control} name="image"><option value="">No extra artwork</option>
              {project.assets.filter((asset) => asset.kind === "image").map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}</select></Field>
          </div>
          {project.assets.some((asset) => asset.kind === "video" || asset.kind === "image") && <details>
            <summary>Transcript-guided B-roll</summary>
            <p>Choose up to eight images or videos with descriptive names.</p>
            <div className="clipping-recordings">
              {project.assets.filter((asset) => asset.kind === "image" || asset.kind === "video").map((asset) =>
                <label key={asset.id}><input type="checkbox" name="broll" value={asset.id} /> {asset.filename}</label>)}
            </div>
          </details>}
          {acceptedStyle?.cut === "shots" && <label>
            <input type="checkbox" name="beatSync" /> Sync cuts to music for video without source audio
          </label>}
          <details><summary>Editorial and export options</summary><div className="clipping-row">
            <Field name="Short title"><input name="title" className={control} maxLength={180} /></Field>
            <Field name="Closing text"><input name="closing" className={control} maxLength={180} /></Field>
            {agent && <label><input type="checkbox" name="agentStyle" /> Use recommended style where available</label>}
            <label><input type="checkbox" name="thumbnail" /> Generate export thumbnails</label>
          </div></details>
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void act(async () => {
            await clippingSend<Candidates>(id, `/analyses/${analysisId}/candidates/select`, {revision: page.revision, ids: selected})
            setPage(await getPage())
            setNotice("Selection saved.")
          })}>Save selection</Button>
          <Button disabled={busy || !selected.length}>Generate {selected.length || "selected"} shorts</Button>
        </form>
      </section>}

      {!!shorts.length && <section className="clipping-card">
        <h3>Generated shorts</h3>
        {shorts.map((short) => {
          const source = recordings.find(asset => asset.id === short.asset_id)
          return <div key={short.project_id} className="grid gap-2">
          <div className="clipping-card-heading">
          <label><input type="checkbox" checked={exportIds.includes(short.project_id)} onChange={(event) => {
            const checked = event.target.checked
            setExportIds((current) => checked ? [...current, short.project_id] : current.filter((id) => id !== short.project_id))
          }} /> {short.name}</label>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={busy || previewActive} onClick={() => void act(async () => {
              const job = await clippingSend<ExportStatus>(id, `/shorts/${short.project_id}/preview`, {revision: short.revision, mode})
              setShortPreview({id: short.project_id, job})
            })}>Render preview</Button>
            <Button size="sm" variant="secondary" onClick={() => openProject(short.project_id)}>Open editor</Button>
          </div>
          </div>
          {source?.kind === "video" && short.start_us != null && short.end_us != null &&
            <ShortDuration short={short} start={short.start_us} end={short.end_us} sourceLength={source.duration_us}
              disabled={busy || previewActive} step={(edge,seconds) => void act(async () => {
                const saved = await clippingSend<Short>(id, `/shorts/${short.project_id}/duration`, {revision:short.revision, edge, seconds}, "PUT")
                setShorts(current => current.map(item => item.project_id === saved.project_id ? saved : item))
                if (shortPreview?.id === saved.project_id) setShortPreview(undefined)
              })}/>}
        </div>})}
        {shortPreview && <p role="status">{shortPreview.job.stage || shortPreview.job.status} · {shortPreview.job.progress ?? 0}%</p>}
        {shortPreview?.job.error && <p role="alert">{shortPreview.job.error}</p>}
        {shortPreview?.job.status === "succeeded" && <video controls playsInline aria-label="Rendered short preview" src={exportVideoUrl(shortPreview.id, shortPreview.job.id)} />}
        <Button size="sm" disabled={busy || !exportIds.length} onClick={() => void act(async () => {
          const queued = await clippingSend<Batch>(id, "/batches", {
            items: shorts.filter(({project_id}) => exportIds.includes(project_id)).map(({project_id, revision, name}) => ({project_id, revision, name})), mode, request_id: crypto.randomUUID(),
          })
          setBatch(queued); setPast((current) => [queued, ...current])
        })}><Film size={15} /> Queue batch export</Button>
      </section>}

      {batch && <section className="clipping-card">
        <h3>Export queue</h3>
        <Field name="Export history"><select className={control} value={batch.id} onChange={(event) => {
          const chosen = past.find((item) => item.id === event.target.value)
          if (chosen) void act(async () => setBatch(await clippingRequest<Batch>(id, `/batches/${chosen.id}`)))
        }}>{past.map(({id, items}) => <option value={id} key={id}>{items.length} shorts · {id.slice(0, 8)}</option>)}</select></Field>
        {batch.items.map((item) => <div key={item.project_id} className="clipping-export">
          <div><strong>{item.name}</strong><p>{item.stage ?? item.status} · {item.progress}%</p></div>
          {item.error && <p role="alert">{item.error}</p>}
          {active(item.status) && <Button size="sm" variant="outline" onClick={() => batchAction("cancel", item.project_id)}>Cancel</Button>}
          {["cancelled", "failed", "interrupted"].includes(item.status) && <Button size="sm" variant="outline" onClick={() => batchAction("retry", item.project_id)}>Retry</Button>}
          {item.status === "succeeded" && <div className="flex gap-2">
            <a download className="underline" href={`/api/projects/${id}/clipping/batches/${batch.id}/${item.project_id}/video`}>Download MP4</a>
            {item.thumbnail_url && <a download className="underline" href={item.thumbnail_url}>Thumbnail</a>}
          </div>}
        </div>)}
      </section>}
    </main>
  </div>
}
