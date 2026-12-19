import { useState } from "react"
import { Button } from "@/components/ui/button"
import { assetUrl, request, type MediaAsset, type Project } from "@/lib/projects"
import { seconds, timestamp } from "@/lib/time"

const profiles = {
  anime: "Anime", movies: "Movies", podcasts: "Podcasts", gaming: "Gaming",
  sports: "Sports", "live-streams": "Live streams", educational: "Educational",
}
type Moment = {
  start_us: number; scene: number; shot: string; motion: number; energy_dbfs: number | null
  events: string[]; concepts: string[]; text: string; subjects: { track: number; kind: string }[]
}
type Hit = {
  match_us?: number; asset_id: string; start_us: number; end_us: number; evidence: Moment; dialogue: string; score: number
}
type Results = { matches: Hit[]; warnings: string[]; indexed: string[] }
export type MediaJob = {
  asset_id: string
  action: { kind: "media_index"; ocr: boolean; deep: boolean; profile: string }
    | { kind: "clip_speech"; start_us: number; end_us: number; model: string }
}
export type MediaData = {
  frames?: number; scenes?: number; tracks?: number; embedding?: string; highlights?: Hit[]; warnings?: string[]
  segments?: { start_us: number; text: string }[]; words_per_minute?: number; questions?: number
}
type Controls = { submit: (job: MediaJob) => Promise<boolean>; busy: boolean }
const field = "min-w-0 w-full rounded-md border bg-background p-2"
const options = Object.entries(profiles).map(([value, label]) => <option key={value} value={value}>{label}</option>)

function SpeechForm({ video, start, end, submit, busy }: Controls & { video: MediaAsset; start: number; end: number }) {
  const [error, setError] = useState("")
  if (!video.has_audio) return <p>No audio track</p>
  function send(form: FormData) {
    try {
      const from = timestamp(form, "start")
      const to = timestamp(form, "end")
      if (to <= from || to - from > 120e6 || to > (video.duration_us ?? 0)) throw new Error("Select up to 120 seconds within the source.")
      setError("")
      void submit({ asset_id: video.id, action: { kind: "clip_speech", start_us: from, end_us: to, model: String(form.get("model")) } })
    } catch (e) { setError(e instanceof Error ? e.message : "Invalid interval") }
  }
  return <details>
    <summary className="cursor-pointer font-medium">Transcribe a selected range</summary>
    <form className="mt-2 grid gap-2" onSubmit={e => { e.preventDefault(); send(new FormData(e.currentTarget)) }}>
      <p>Use a cached local Whisper model. Only the selected audio is transcribed.</p>
      <div className="grid grid-cols-3 gap-2">
        <label>Start (s)<input className={field} required name="start" inputMode="decimal" defaultValue={seconds(start)} /></label>
        <label>End (s)<input className={field} required name="end" inputMode="decimal" defaultValue={seconds(end)} /></label>
        <label>Whisper<select className={field} name="model"><option>tiny</option><option>base</option><option>small</option></select></label>
      </div>
      {error && <p role="alert">{error}</p>}
      <Button size="sm" disabled={busy}>Review clip transcription</Button>
    </form>
  </details>
}

function Hits({ hits, project, ...controls }: Controls & { hits: Hit[]; project: Project }) {
  const [selected, select] = useState<Hit>()
  return <ol className="grid gap-2">
    {hits.map(hit => {
      const asset = project.assets.find(a => a.id === hit.asset_id)
      if (!asset) return null
      const m = hit.evidence
      return <li key={hit.asset_id + ":" + m.start_us} className="grid gap-1 rounded-lg bg-muted p-3">
        <strong className="break-words">{asset.filename} · {seconds(hit.start_us)}–{seconds(hit.end_us)} s</strong>
        <p>Match at {seconds(hit.match_us ?? m.start_us)} s · Scene {m.scene} · {m.shot} · {Math.round(100 * m.motion)}% motion {m.energy_dbfs != null && "· " + m.energy_dbfs + " dBFS"}</p>
        <small>{[...m.events, ...m.concepts, ...m.subjects.map(s => s.kind + " #" + s.track)].join(" · ")}</small>
        {m.text && <p className="break-words">On screen · {m.text}</p>}
        {hit.dialogue && <p className="break-words">Speech · {hit.dialogue}</p>}
        <Button type="button" variant="outline" size="sm" onClick={() => select(selected === hit ? undefined : hit)}>
          {selected === hit ? "Hide preview" : "Preview match"}</Button>
        {selected === hit && <>
          <video controls preload="metadata" aria-label="Indexed video preview" className="max-h-56 w-full bg-black"
            src={assetUrl(project.id, asset.id) + "#t=" + seconds(hit.match_us ?? m.start_us) + "," + seconds(hit.end_us)} />
          <SpeechForm {...controls} video={asset} start={hit.start_us} end={hit.end_us} />
        </>}
      </li>
    })}
  </ol>
}

export function MediaResult({ data, ...props }: Controls & { project: Project; data: MediaData }) {
  return <>
    {data.warnings?.map(w => <p key={w}>{w}</p>)}
    {data.highlights && <>
      <p>{data.scenes} scenes · {data.frames} indexed frames · {data.tracks} tracks · {data.embedding}</p>
      <strong>Ranked highlights</strong>
      <Hits {...props} hits={data.highlights} />
    </>}
    {data.segments && <>
      <p>{data.words_per_minute} words/min · {data.questions} questions</p>
      {!data.segments.length && <p>No speech recognized in this range.</p>}
      {data.segments.map((s,i) => <p key={i}>{seconds(s.start_us)} s · {s.text}</p>)}
    </>}
  </>
}

export function MediaIntelligence({ videos, project, submit, busy }: Controls & { videos: MediaAsset[]; project: Project }) {
  const [source, setSource] = useState(videos[0].id)
  const [profile, setProfile] = useState("movies")
  const [results, setResults] = useState<Results>()
  const [error, setError] = useState("")
  const [searching, setSearching] = useState(false)
  const video = videos.find(v => v.id === source) ?? videos[0]
  async function search(form: FormData) {
    setError("")
    setSearching(true)
    try {
      setResults(await request<Results>("/" + project.id + "/workflows/media/search", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ asset_id: form.has("all") ? null : video.id, profile, query: form.get("query") }),
      }))
    } catch (e) { setError(e instanceof Error ? e.message : "Search failed.") }
    finally { setSearching(false) }
  }
  return <details className="rounded-xl border bg-card p-3">
    <summary className="cursor-pointer font-semibold">Media intelligence</summary>
    <div className="mt-3 grid gap-3">
      <p>Find scenes and highlights without transcribing the source. Change the profile to rank the same index differently.</p>
      <label>Video to analyze<select className={field} value={video.id} onChange={e => { setSource(e.target.value); setResults(undefined) }}>
        {videos.map(v => <option key={v.id} value={v.id}>{v.filename}</option>)}</select></label>
      <label>Analysis profile<select className={field} value={profile} onChange={e => { setProfile(e.target.value); setResults(undefined) }}>{options}</select></label>
      <form className="grid gap-2" onSubmit={e => {
        e.preventDefault()
        const form = new FormData(e.currentTarget)
        void submit({ asset_id: video.id, action: { kind: "media_index", profile, ocr: form.has("ocr"), deep: form.has("deep") } })
      }}>
        <label><input type="checkbox" name="ocr" defaultChecked /> Read on-screen text with local Tesseract</label>
        <label><input type="checkbox" name="deep" /> Deep visual search with local CLIP weights</label>
        <Button disabled={busy}>Index video</Button>
      </form>
      <SpeechForm key={video.id} video={video} start={0} end={Math.min(video.duration_us ?? 0, 30e6)} submit={submit} busy={busy} />
      <form className="grid gap-2 border-t pt-3" onSubmit={e => { e.preventDefault(); void search(new FormData(e.currentTarget)) }}>
        <label>Search indexed media<input className={field} name="query" maxLength={256} placeholder="Quiet red scene, talking, scoreboard…" /></label>
        <label><input type="checkbox" name="all" /> Search all indexed videos in this project</label>
        <Button variant="outline" disabled={searching}>{searching ? "Searching…" : "Search or rank highlights"}</Button>
      </form>
      {error && <p role="alert">{error}</p>}
      {results && <>
        {results.warnings.map(w => <p key={w}>{w}</p>)}
        {!results.indexed.length ? <p>Index a video to search it.</p> : !results.matches.length ? <p>No matching moments found.</p> :
          <Hits hits={results.matches} project={project} submit={submit} busy={busy} />}
      </>}
    </div>
  </details>
}
