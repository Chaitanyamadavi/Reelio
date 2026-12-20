import { useEffect, useRef, useState } from "react"
import { ArrowUpRight } from "lucide-react"
import { presets, type Preset } from "@/lib/background"
import { uploadLongRecording } from "@/lib/clipping"
import { createProject, importAsset, loadTimeline } from "@/lib/projects"
import { editVisual } from "@/lib/visual"

const examples = import.meta.glob<string>("./assets/backgrounds/*.mp4", {
  eager: true, query: "?url", import: "default",
})

export default function ReadyTemplates() {
  const input = useRef<HTMLInputElement>(null)
  const chosen = useRef<Preset>("classic-blur")
  const request = useRef<AbortController | null>(null)
  const [status, setStatus] = useState("")
  const [error, setError] = useState("")
  const grid = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!grid.current || typeof IntersectionObserver === "undefined") return
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const clip = entry.target as HTMLVideoElement
        if (entry.isIntersecting) void clip.play().catch(() => {})
        else clip.pause()
      }
    })
    grid.current.querySelectorAll("video").forEach(clip => observer.observe(clip))
    return () => observer.disconnect()
  }, [])
  useEffect(() => () => request.current?.abort(), [])

  async function start(file: File) {
    const preset = chosen.current
    const controller = new AbortController()
    const {signal} = controller
    request.current = controller
    setStatus("Importing video…")
    setError("")
    try {
      const project = await createProject(`${presets[preset]} · ${file.name}`.slice(0,100))
      const asset = file.size >= 64 * 1024 * 1024
        ? await uploadLongRecording(project.id, file, signal, true, p => setStatus(`Importing video · ${Math.round(p*100)}%`))
        : await importAsset(project.id, file, signal, true)
      if (asset.kind !== "video" || !asset.duration_us) throw new Error("Choose a video with a known duration.")
      setStatus(`Applying ${presets[preset]}…`)
      const state = await loadTimeline(project.id, signal)
      await editVisual(project.id, state.revision, {operation:"video_background", preset}, signal)
      if (!signal.aborted) window.location.hash = `editor/${project.id}/manual`
    } catch (e) {
      if (!signal.aborted) setError(e instanceof Error ? e.message : "Could not import this video.")
    } finally {
      setStatus("")
    }
  }

  return <section id="templates" className="marketing-section">
    <div className="section-heading">
      <h2>Ready-to-Go Templates</h2>
      <p>Pick a look and choose a video. Your editable 9:16 project opens with the effect applied.</p>
    </div>
    <input hidden type="file" ref={input} accept="video/*,.mkv,.m4v" onChange={event => {
      const file = event.target.files?.[0]
      event.target.value = ""
      if (file) void start(file)
    }}/>
    <div ref={grid} className="ready-templates">
      {Object.entries(presets).map(([id, name]) =>
        <button key={id} disabled={!!status} aria-label={`Use ${name} template`} onClick={() => {
          chosen.current = id as Preset
          input.current?.click()
        }}>
          <video src={examples[`./assets/backgrounds/${id}.mp4`]} muted loop playsInline preload="metadata" aria-hidden="true"/>
          <span>{name} <ArrowUpRight size={17}/></span>
        </button>)}
    </div>
    {status && <p role="status">{status}</p>}
    {error && <p role="alert">{error}</p>}
  </section>
}
