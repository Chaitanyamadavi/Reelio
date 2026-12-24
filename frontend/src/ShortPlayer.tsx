import { useEffect, useRef, useState } from "react"
import { Maximize, Minimize, Pause, Play } from "lucide-react"
import { Button } from "@/components/ui/button"
import type { Layout, Short, Variant } from "@/lib/clipping"
import { describe, previewShort } from "@/lib/shorts"
import { ProjectRequestError } from "@/lib/projects"

const variants = ["vertical", "horizontal"] as const
const labels = { vertical: "Vertical · 9:16", horizontal: "Horizontal · 16:9" }

// Wait for the previous worker's cancellation receipt before taking the single Eco slot.
let slot = Promise.resolve()
type Preview = { src?: string; stage?: string; error?: string }

function usePreview(project: string, short: Short, format: Variant, regenerate=false, before=false) {
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<Preview>({})
  const active = useRef<AbortController | null>(null)
  const { project_id, revision } = short
  const layout = JSON.stringify(short.layouts?.[format])
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    active.current = controller
    slot = slot.then(async () => {
      while (!signal.aborted) {
        try {
          const src = await previewShort(project, { project_id, revision }, format, signal,
            (stage, percent) => { if (!signal.aborted) setState({stage: stage + (percent == null ? "" : ` · ${percent}%`)}) },regenerate,before)
          if (!signal.aborted) setState({src})
          return
        } catch (error) {
          if (signal.aborted) return
          if (error instanceof ProjectRequestError && error.status === 409 && /already running|processing media/.test(error.message)) {
            setState({stage:"Waiting for render slot"})
            await new Promise(resolve => setTimeout(resolve, 500))
            continue
          }
          setState({error: "Preview failed. " + describe(error)})
          return
        }
      }
    })
    return () => controller.abort()
  }, [attempt, project, project_id, revision, layout, format,regenerate,before])
  return {
    ...state,
    cancel() { active.current?.abort(); setState({error:"Preview cancelled"}) },
    retry() { setState({}); setAttempt(n => n + 1) },
    failed() { setState({error:"Playback failed"}) },
  }
}

type Props = {
  regenerate?:boolean
  project: string; short: Short; duration: number; aspect: number; disabled: boolean
  thumbnail: (time:number) => void
  save: (format: Variant, layout: Layout) => void
}

function Pane({compare,originalAudio,regenerate,expanded, toggle, project, short, format, aspect, disabled, save, active, video, onTime, onReady, pause, time, guides, setGuides}: Props & {
  compare:boolean; originalAudio:boolean
  expanded: boolean; toggle: (button: HTMLButtonElement) => void
  guides: boolean; setGuides: (on: boolean) => void
  format: Variant; active: boolean; video: React.RefObject<HTMLVideoElement | null>
  onTime: () => void; onReady: () => void; pause: () => void; time: number
}) {
  const vertical = format === "vertical"
  const before = compare && !vertical
  const canvasFraming = vertical && short.canvas && short.canvas.framing.mode !== "inherit"
  const label = compare ? (before ? "Before · source cut" : "After · edited") : vertical&&short.canvas?"Canvas · "+short.canvas.aspect:labels[format]
  const preview = usePreview(project, short, format,regenerate && !before,before)
  const layout: Layout = short.layouts?.[format] ?? {framing: vertical ? "timeline" : "fit", x:.5, y:.5}
  useEffect(() => {
    const player = video.current
    return () => { if (player && !player.paused) player.pause() }
  }, [preview.src, video])
  const drag = useRef<{x:number; y:number} | null>(null)
  function change(next: Layout) {
    pause()
    save(format, next)
  }
  return <section className="short-pane" aria-label={label} data-active={active}>
    <strong>{label}</strong>
    <div className="short-screen" data-vertical={vertical||before}>
      {preview.src ? <video ref={video} src={preview.src} aria-label={(before?"before":format) + " preview"} playsInline muted={compare && originalAudio ? vertical : !vertical}
        onLoadedMetadata={e => { e.currentTarget.currentTime = time; onReady() }}
        onTimeUpdate={vertical ? onTime : undefined} onEnded={vertical ? pause : undefined}
        onError={() => { pause(); preview.failed() }}
        onPointerDown={e => {
          if (disabled || before || canvasFraming) return
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = {x:e.clientX, y:e.clientY}
        }}
        onPointerCancel={() => { drag.current = null }}
        onPointerUp={e => {
          if (!drag.current || disabled) return
          const dx = e.clientX - drag.current.x, dy = e.clientY - drag.current.y
          drag.current = null
          if (Math.hypot(dx, dy) < 3) return
          const rect = e.currentTarget.getBoundingClientRect()
          // Ignore the letterboxing around the actual output canvas.
          const ratio = e.currentTarget.videoWidth/e.currentTarget.videoHeight||(vertical ? 9 / 16 : 16 / 9)
          // Drag distances refer to the inner picture when using Showcase.
          const fraction = layout.showcase ? .74 * layout.showcase.window : 1
          const height = Math.min(rect.height, rect.width / ratio) * fraction
          const width = height * ratio
          const scale = Math.max(width / aspect, height)
          const clamp = (point:number, span:number) => Math.max(span / 2, Math.min(1 - span / 2, point))
          change({...layout, framing:"fill", x:clamp(layout.x - dx / scale / aspect, width / scale / aspect),
            y:clamp(layout.y - dy / scale, height / scale)})
        }}/> : <div role="status">
          {preview.error ?? preview.stage ?? "Preparing preview…"}
          <Button size="sm" variant="secondary" onClick={preview.error ? preview.retry : preview.cancel}>
            {preview.error ? "Retry preview" : "Cancel preview"}
          </Button>
        </div>}
      {vertical && guides && <span className="short-guides" aria-hidden/>}
      <Button className="short-fullscreen" size="icon-sm" variant="secondary"
        aria-label={expanded ? "Exit fullscreen" : `Fullscreen ${format}`}
        onClick={e => toggle(e.currentTarget)}>{expanded ? <Minimize/> : <Maximize/>}</Button>
    </div>
    {!before && <>{canvasFraming ? <small>Use Live framing to position the video, or choose Auto · template to edit the layout.</small> : <div className="shorts-actions">
      {(["fill", "fit", "split", "timeline"] as const).map(framing => <Button key={framing} size="sm" variant="outline"
        disabled={disabled} aria-pressed={framing === layout.framing}
        onClick={() => change({...layout, framing, x:.5, y:.5})}>{({fill:"Fill",fit:"Fit",split:"Split screen",timeline:"Use camera"})[framing]}</Button>)}
      <small>Drag to reframe</small>
    </div>}
    <label>Captions <select aria-label={format + " caption placement"} disabled={disabled} value={layout.caption_y ?? ""}
      onChange={e => change({...layout, caption_y: Number(e.target.value) || null})}>
      <option value="">Timeline</option><option value="25">Top</option><option value="55">Middle</option><option value="85">Bottom</option>
    </select></label></>}
    {vertical && <label><input type="checkbox" checked={guides} onChange={e => setGuides(e.target.checked)}/> Safe-area guides</label>}
  </section>
}

export default function ShortPlayer(props: Props) {
  const vertical = useRef<HTMLVideoElement>(null)
  const horizontal = useRef<HTMLVideoElement>(null)
  const shell = useRef<HTMLDivElement>(null)
  const opener = useRef<HTMLButtonElement | null>(null)
  const [compare, setCompare] = useState(!!props.short.recipe)
  const [originalAudio, setOriginalAudio] = useState(false)
  const [expanded, expand] = useState<Variant>()
  function close() {
    expand(undefined)
    if (document.fullscreenElement === shell.current) void document.exitFullscreen()
    opener.current?.focus()
  }
  function toggle(format: Variant, button: HTMLButtonElement) {
    if (expanded) { close(); return }
    opener.current = button
    setTab(format)
    expand(format)
    button.focus()
    // Keep the same two video nodes and transport in native and fallback modes.
    if (shell.current?.requestFullscreen) {
      void shell.current.requestFullscreen().catch(() => { /* expanded in-app */ })
    }
  }
  useEffect(() => {
    if (!expanded) return
    const onExit = () => { if (!document.fullscreenElement) close() }
    document.addEventListener("fullscreenchange", onExit)
    return () => {
      document.removeEventListener("fullscreenchange", onExit)
    }
  }, [expanded])
  const [guides, setGuides] = useState(false)
  const [tab, setTab] = useState<Variant>("vertical")
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState(props.duration)
  const [playing, setPlaying] = useState(false)
  const [error, setError] = useState("")
  function pause() {
    const primary = vertical.current
    primary?.pause()
    horizontal.current?.pause()
    if (primary?.readyState) sync()
    setPlaying(false)
  }
  function seek(next: number) {
    if (horizontal.current) horizontal.current.playbackRate = 1
    for (const v of [vertical.current, horizontal.current]) if (v) v.currentTime = next
    setTime(next)
  }
  function sync() {
    const a = vertical.current, b = horizontal.current
    if (!a) return
    setTime(a.currentTime)
    if (!b || !b.readyState) return
    // The vertical edit owns the transport. Avoid retiming audible source audio.
    const drift = a.currentTime - b.currentTime
    if (a.paused || a.ended || Math.abs(drift) > .1) {
      b.playbackRate = 1
      if (!b.seeking && Math.abs(drift) > .001) b.currentTime = a.currentTime
    } else if (!a.seeking && !b.seeking) {
      b.playbackRate = !b.muted || Math.abs(drift) < .01 ? 1 : 1 + Math.max(-.06, Math.min(.06, drift))
    }
  }
  async function play() {
    const a = vertical.current, b = horizontal.current
    if (!a || !b || !a.readyState || !b.readyState) {
      setError("Wait for both previews to load.")
      return
    }
    setError("")
    if (a.ended) seek(0)
    else if (Math.abs(a.currentTime - b.currentTime) > .01) b.currentTime = a.currentTime
    a.muted = compare && originalAudio
    b.muted = !a.muted
    b.playbackRate = 1
    setPlaying(true)
    try { await Promise.all([a.play(), b.play()]) }
    catch { pause(); setError("Playback interrupted. Press play to retry.") }
  }
  return <>
    <div className="shorts-actions">
      <Button size="sm" variant="outline" aria-pressed={compare} onClick={()=>{pause();setCompare(!compare);setOriginalAudio(false);setTab("vertical")}}>
        {compare?"Show horizontal preview":"Compare before and after"}
      </Button>
      {compare && <label><input type="checkbox" checked={originalAudio} onChange={e=>setOriginalAudio(e.target.checked)}/> Listen to source audio</label>}
    </div>
    <div ref={shell} className="short-player" data-expanded={!!expanded}
      role={expanded ? "dialog" : undefined} aria-modal={expanded ? true : undefined}
      aria-label={expanded ? labels[expanded] : undefined}
      onKeyDown={event => {
        if (!expanded) return
        if (event.key === "Escape") { event.preventDefault(); close() }
        if (event.key === "Tab") {
          const first = opener.current
          const last = event.currentTarget.querySelector("input[type=range]") as HTMLInputElement
          if (event.shiftKey && event.target === first) { event.preventDefault(); last.focus() }
          if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus() }
        }
      }}>
    <div className="short-tabs" role="tablist">{variants.map(format =>
      <Button key={format} role="tab" aria-selected={tab === format} variant={tab === format ? "default" : "outline"}
        onClick={() => { sync(); setTab(format) }}>{compare ? format==="vertical"?"After":"Before":format==="vertical"&&props.short.canvas?"Canvas · "+props.short.canvas.aspect:labels[format]}</Button>)}</div>
    <div className="short-pair" data-compare={compare}>{variants.map(format =>
      <Pane compare={compare} originalAudio={originalAudio} key={format + (format==="horizontal" && compare ? "-before":"") + JSON.stringify(props.short.layouts?.[format])} {...props} expanded={expanded === format} toggle={button => toggle(format, button)} format={format} active={tab === format} guides={guides} setGuides={setGuides}
        video={format === "vertical" ? vertical : horizontal} pause={pause} time={time} onTime={sync}
        onReady={() => { setDuration(vertical.current?.duration || props.duration); setError("") }}/>)}</div>
    <div className="short-transport">
      <Button size="icon-sm" aria-label={playing ? "Pause" : "Play"} onClick={playing ? pause : play}>{playing ? <Pause/> : <Play/>}</Button>
      <input type="range" aria-label="Seek short" min={0} max={duration} step=".001" value={time} onChange={e => seek(+e.target.value)}/>
      <span>{time.toFixed(1)} / {duration.toFixed(1)} s</span>
    </div>
    {error && <p role="status">{error}</p>}
    </div>
    {props.short.review === "approved" && <div className="shorts-actions">
      <Button variant="outline" size="sm" disabled={props.disabled} onClick={() => {
        pause()
        const player = vertical.current
        if (player?.readyState) props.thumbnail(Math.round(Math.max(0, Math.min(player.currentTime,player.duration-1/30))*1e6))
        else setError("Wait for the vertical preview to load.")
      }}>Use current frame as thumbnail</Button>
      {props.short.thumbnail_us != null && <small>Thumbnail at {(props.short.thumbnail_us/1e6).toFixed(2)} s</small>}
    </div>}
  </>
}
