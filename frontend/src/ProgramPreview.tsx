import { SceneComposition, type Layer, type Scene } from "../../renderer/src/scene"
import { brandDefaults } from "@/lib/scene"
import { Graphic } from "../../renderer/src/graphic"
import { activeElements } from "../../renderer/src/motion"
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react"
import { Maximize, Pause, Play, Video } from "lucide-react"
import { Button } from "@/components/ui/button"
import { assetUrl, createSourceProxy, cancelExport, exportStatus, exportVideoUrl, type RenderMode, type ExportStatus, type Clip, type Project, type TimelineState } from "@/lib/projects"
import {CanvasBar,DragSurface} from "@/CanvasBar"
import {projectCanvas,frameCamera,manualRect,showcaseWindow,type Change} from "@/lib/canvas"
import { cameraPicture } from "@/lib/camera"
import ShowcasePreview from "@/ShowcasePreview"
import BackgroundPreview from "@/BackgroundPreview"
import { seconds } from "@/lib/time"

function SceneVideo({ src, time, style }: {src: string; time: number; style: CSSProperties}) {
  const video = useRef<HTMLVideoElement>(null)
  useEffect(() => {
    const node = video.current
    if (!node) return
    function sync() {
      if (!node) return
      const target = Math.min(time / 1e6, Math.max(0, node.duration - 0.04))
      if (Number.isFinite(target) && Math.abs(node.currentTime - target) > 0.03) node.currentTime = target
    }
    sync()
    node.addEventListener("loadedmetadata", sync, { once: true })
    return () => node.removeEventListener("loadedmetadata", sync)
  }, [src, time])
  return <video ref={video} src={src} style={style} muted playsInline preload="metadata" />
}

export default function ProgramPreview({ project, timeline, clips, time, span, setTime, playing, setPlaying, revision, mode, onReview,changeCanvas,canvasDisabled,projectOnly }: {
  projectOnly?:boolean; changeCanvas?:(change:Change)=>void; canvasDisabled?:boolean
  project: Project; timeline?: TimelineState["timeline"]; clips: Clip[]; time: number; span: number; setTime: (time: number) => void; playing: boolean; setPlaying: (playing: boolean) => void; revision?: number; mode: RenderMode; onReview?: () => void
}) {
  const screen = useRef<HTMLDivElement>(null)
  const picture = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: 1, height: 1 })
  useEffect(() => {
    if (!picture.current || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(([entry]) => {
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    observer.observe(picture.current)
    return () => observer.disconnect()
  }, [])
  const video = useRef<HTMLMediaElement>(null)
  const at = useRef(time)
  const previousClip = useRef<string | undefined>(undefined)
  const [quality, setQuality] = useState("source")
  const [proxy, setProxy] = useState<{ assetId: string; mode: RenderMode; job: ExportStatus } | null>(null)
  const [startingProxy, setStartingProxy] = useState(false)
  const [proxyError, setProxyError] = useState("")
  const activeProxy = proxy?.job.status === "queued" || proxy?.job.status === "running"
  const pictureTime = Math.min(time, Math.max(0, span - 1))
  const [zoom, setZoom] = useState("fit")
  const [error, setError] = useState<{ message: string; source?: string }>({ message: "" })
  const clip = clips.find((clip) => pictureTime >= clip.timeline_start_us && pictureTime < clip.timeline_start_us + clip.source_end_us - clip.source_start_us)
  const mix = timeline?.audio
  const muteScreen = !!mix && (mix.source_mute || (!!clip && mix.detached.includes(clip.id))
    || (!mix.source_solo && mix.tracks.some((track) => track.solo && !track.mute)))
  const asset = project.assets.find(({ id }) => id === clip?.asset_id)
  const sourceTime = clip ? clip.source_start_us + pictureTime - clip.timeline_start_us : 0
  const usingProxy = quality === "proxy" && proxy?.assetId === asset?.id && proxy?.mode === mode && proxy.job.status === "succeeded"
  const source = asset ? (usingProxy ? exportVideoUrl(project.id, proxy.job.id) : assetUrl(project.id, asset.id)) : undefined
  const [guides,guide]=useState(false)
  const [clipOnly,setClipOnly]=useState(false)
  const outer=useMemo(()=>projectCanvas(project,timeline),[project,timeline])
  const {canvas,original}=outer
  const layout = timeline?.production?.layout
  const show = !timeline?.background && layout?.showcase
  const facecam = !timeline?.background && layout?.facecam_id
  const faceSize = Math.round(Math.min(outer.width,outer.height)*.29/2)*2
  const inner=show?showcaseWindow(outer,original,layout?.framing==="fit",show.window):outer
  const {width,height}=inner
  const frame=clip?.framing??canvas.framing
  const savedCamera = timeline?.camera?.find((effect) => effect.clip_id === clip?.id)
  const split=layout?.framing==="split"||(!timeline?.background&&savedCamera?.framing==="split")
  const background = !split&&["manual","fit","inherit"].includes(frame.mode)?timeline?.background:undefined
  const vertical = background ?? timeline?.production
  const automatic = savedCamera && layout?.framing === "fill" ? {
    ...savedCamera, framing: "manual" as const,
    transform: {...savedCamera.transform, x:layout.x, y:layout.y},
    keyframes: savedCamera.keyframes.map(frame=>({...frame, x:layout.x, y:layout.y})),
  } : savedCamera && layout?.framing === "fit" ? {...savedCamera, framing:"fit" as const} : savedCamera
  const camera=frameCamera(frame,automatic,clip)
  const manual=asset?.resolution&&frame.mode==="manual"?manualRect(frame,asset.resolution,{width,height}):undefined
  let pictureStyle: CSSProperties | undefined
  if (manual) {
    pictureStyle = {
      inset:"auto", objectFit:"fill", width:manual.width/width*100+"%", height:manual.height/height*100+"%",
      left:manual.x/width*100+"%", top:manual.y/height*100+"%",
    }
  } else if (frame.mode === "stretch") {
    pictureStyle = {objectFit:"fill"}
  } else if (camera && asset?.resolution) {
    pictureStyle = cameraPicture(camera, asset.resolution, {width,height}, sourceTime)
  } else if (["smart","fill"].includes(frame.mode)) {
    pictureStyle = {objectFit:"cover"}
  } else if (frame.mode === "inherit" && layout?.framing === "fill" && asset?.resolution) {
    const scale = Math.max(width/asset.resolution.width, height/asset.resolution.height)
    const position = (center:number, visible:number) =>
      (visible>=1 ? .5 : Math.max(0,Math.min(1,(center-visible/2)/(1-visible))))*100+"%"
    pictureStyle = {
      objectFit:"cover",
      objectPosition:position(layout.x,width/(asset.resolution.width*scale))+" "+position(layout.y,height/(asset.resolution.height*scale)),
    }
  }

  useEffect(() => {
    if (!activeProxy || !proxy) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const job = await exportStatus(project.id, proxy.job.id, controller.signal)
        if (!controller.signal.aborted) setProxy({ ...proxy, job })
      } catch (error) {
        if (!controller.signal.aborted) {
          setProxyError(error instanceof Error ? error.message : "Could not check proxy status.")
          setProxy(null)
        }
      }
    }, 650)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [activeProxy, project.id, proxy])

  async function prepareProxy() {
    if (!asset || revision === undefined || startingProxy || activeProxy) return
    setStartingProxy(true)
    setProxyError("")
    try {
      const job = await createSourceProxy(project.id, asset.id, revision, mode)
      setProxy({ assetId: asset.id, mode, job })
      setQuality("proxy")
    } catch (error) {
      setProxyError(error instanceof Error ? error.message : "Could not prepare a source proxy.")
    } finally {
      setStartingProxy(false)
    }
  }

  async function stopProxy() {
    if (!proxy) return
    try {
      const job = await cancelExport(project.id, proxy.job.id)
      setProxy((current) => current?.job.id === job.id && current.job.status !== "cancelled" ? { ...current, job } : current)
    } catch (error) {
      setProxyError(error instanceof Error ? error.message : "Could not cancel the source proxy.")
    }
  }

  const playbackRate = ((vertical || timeline?.canvas) && asset?.frame_rate) || project.settings.frame_rate
  useEffect(() => { at.current = time }, [time])
  useEffect(() => {
    if (!playing) return
    const start = performance.now()
    const origin = at.current >= span ? 0 : at.current
    let frame: number
    const rate = playbackRate
    const interval = 1000 / Math.min(rate.numerator / rate.denominator, mode === "eco" ? 30 : 60)
    let lastFrame = -1
    function tick(now: number) {
      const next = Math.min(span, origin + Math.round((now - start) * 1000))
      const index = Math.floor((now - start) / interval)
      if (next === span || index !== lastFrame) setTime(next)
      lastFrame = index
      if (next < span) frame = requestAnimationFrame(tick)
      else setPlaying(false)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, setPlaying, setTime, span, mode, playbackRate])

  useEffect(() => {
    const element = video.current
    if (!element) return
    const crossedCut = previousClip.current !== clip?.id
    const sync = () => {
      previousClip.current = clip?.id
      if (Math.abs(element.currentTime - sourceTime / 1e6) > (playing && !crossedCut ? 0.22 : 0.001)) {
        element.currentTime = sourceTime / 1e6
      }
    }
    if (element.readyState > 0) sync()
    else element.addEventListener("loadedmetadata", sync, { once: true })
    return () => element.removeEventListener("loadedmetadata", sync)
  }, [source, sourceTime, playing, clip?.id])

  useEffect(() => {
    const element = video.current
    if (!element) return
    if (playing) void element.play().then(() => {
      if (element === video.current) setError({ message: "" })
    }).catch(error => {
      if (element === video.current && error.name !== "AbortError") {
        setPlaying(false)
        setError({ source, message: "Playback failed. Check the source or try a preview proxy." })
      }
    })
    else if (!element.paused) element.pause()
  }, [playing, source, setPlaying])

  useEffect(() => {
    if (video.current) video.current.volume = Math.min(1, 10 ** ((mix?.source_gain_db ?? 0) / 20))
  }, [source, mix?.source_gain_db])

  const scenes = timeline?.canvas && Math.min(width,height)>=64
    ? timeline.scenes?.map(scene=>({...scene,width,height})) ?? [] : timeline?.scenes ?? []
  const visibleScene = scenes.some((scene) => scene.start_us <= pictureTime && pictureTime < scene.start_us + scene.duration_us)
  function previewMedia(id: string, layer: Layer, _scene: Scene, local: number, style: CSSProperties) {
    const file = project.assets.find((asset) => asset.id === id)
    if (!file) return null
    const src = assetUrl(project.id, id)
    return file.kind === "video" ? <SceneVideo src={src} style={style}
      time={Math.max(0, Math.min((layer.source_end_us ?? file.duration_us ?? Infinity) - 1, layer.source_start_us + local))} />
      : <img src={src} alt="" style={style} />
  }
  const captions = (timeline?.text ?? []).filter((text) => {
    const clock = text.asset_id ? sourceTime : pictureTime
    return (!text.asset_id || text.asset_id === asset?.id) && clock >= text.start_us && clock < text.end_us
  })

  const content=<>
        {asset?.kind === "video" && <video ref={(node) => { video.current = node }} key={source} src={source} style={background||split ? {opacity:0} : pictureStyle} muted={muteScreen} playsInline preload="auto" onLoadedMetadata={(event) => {
          if (event.currentTarget.videoWidth === 0) setError({ source, message: "This source video codec requires a preview proxy. Choose one under Preview quality." })
        }} onError={() => setError({ source, message: "This source video codec requires a preview proxy. Choose one under Preview quality." })} />}
        {(background||split) && asset?.kind === "video" && <BackgroundPreview split={split} frame={frame} aspect={width/height} outputWidth={width}
          camera={split||frame.mode==="fit"||frame.mode==="inherit"&&timeline?.production?.recipe?savedCamera:undefined} key={`background-${source}`} video={video} background={background}
          project={project.id} time={pictureTime} playing={playing} width={Math.min(width, Math.round((mode==="eco"?640:mode==="balanced"?1280:1920)*Math.min(1,width/height)))}/>}
        {asset?.kind === "image" && <img src={source} alt={asset.filename} />}
        {asset?.kind === "audio" && <audio ref={(node) => { video.current = node }} key={source} src={source} muted={muteScreen} preload="metadata" />}
        {!visibleScene && (!asset || asset.kind === "audio") && <div className="program-placeholder"><Video size={25}/><span>{asset?.filename || (span ? "Timeline gap" : "Add media to the timeline")}</span></div>}
        {visibleScene && <SceneComposition time={pictureTime} renderMedia={previewMedia} manifest={{
          width:size.width*width/outer.width, height:size.height*height/outer.height, version: 1, frames: 1, numerator: project.settings.frame_rate.numerator, denominator: project.settings.frame_rate.denominator,
          scenes, brand: timeline?.brand ?? brandDefaults, elements: [], transitions: [], images: {}, windows: [],
        }} />}
        {activeElements(timeline?.motion ?? [], pictureTime).map((element) => <Graphic key={element.id} element={element}
          time={pictureTime} fontSize={`${element.properties.font_size * height / width / 7.2}cqw`}
          renderImage={(id) => id && <img src={assetUrl(project.id, id)} alt="" style={{ width: "100%", height: "100%", objectFit: "contain" }} />}
        />)}
        {captions.map(({ id, style, text, asset_id }) => <span key={id} className="program-caption" style={{
          left: style.x + "%", top: (asset_id ? layout?.caption_y ?? style.y : style.y) + "%", color: style.colour, background: style.background ?? undefined,
          fontFamily: style.font_family, fontWeight: style.font_weight, opacity: style.opacity / 100,
          fontSize: `${style.font_size * height / 720 / width * 100}cqw`,
          transform: `translate(${style.alignment==="left"?0:style.alignment==="right"?-100:-50}%, -100%)`,
        }}>{text}</span>)}
        {changeCanvas&&!canvasDisabled&&clip&&frame.mode==="manual"&&!split&&<DragSurface frame={frame} change={framing=>changeCanvas(!projectOnly&&(clipOnly||clip.framing)?{clip_id:clip.id,framing}:{canvas:{...canvas,framing}})}/>}
  </>
  return <section className="program" aria-label="Video preview">
    <div className="monitor-header">
    {changeCanvas&&<CanvasBar value={canvas} original={original} change={changeCanvas} clip={projectOnly?undefined:clip} scope={clipOnly&&!!clip} onScope={setClipOnly} guides={guides} toggle={()=>guide(!guides)} disabled={canvasDisabled}/>}
    <div className="program-heading"><h2>Program monitor</h2><div className="program-options">
      {onReview && <Button type="button" size="sm" variant="outline" onClick={onReview}>Edited preview</Button>}
      <span>{outer.width} × {outer.height}</span>
      {asset?.kind === "video" && <select aria-label="Preview quality" value={usingProxy ? "proxy" : "source"} disabled={startingProxy || activeProxy}
        onChange={(event) => { if (event.target.value === "source") setQuality("source"); else void prepareProxy() }}>
        <option value="source">Source quality</option>
        <option value="proxy">{mode === "eco" ? "360p" : mode === "balanced" ? "720p" : "1080p"} proxy</option>
      </select>}
    </div></div>
    </div>
    <div className="program-stage" ref={screen}>
      <div ref={picture} className={`program-picture zoom-${zoom}`} style={{ "--aspect": outer.width / outer.height } as React.CSSProperties}>
        {show && clips[0] ? <>
          <ShowcasePreview show={show} canvas={outer} inner={inner} time={pictureTime} span={span} project={project.id} source={clips[0].asset_id} />
          <div className="program-window" style={{width:width/outer.width*100+"%",height:height/outer.height*100+"%",outline:`1px solid rgba(255,255,255,${Math.min(1,pictureTime/320000)})`}}>
            {content}
          </div>
        </>:content}
        {facecam&&<SceneVideo src={assetUrl(project.id,facecam)} time={sourceTime} style={{position:"absolute",top:"4%",right:"4%",left:"auto",objectFit:"cover",width:faceSize/outer.width*100+"%",height:faceSize/outer.height*100+"%"}}/>}
        {guides&&<div className="canvas-guides" aria-label="Safe area"><div/></div>}

      </div>
    </div>
    <div className="program-controls">
      <Button variant="ghost" size="icon-sm" aria-label={playing ? "Pause" : "Play"} disabled={!span} onClick={() => setPlaying(!playing)}>{playing ? <Pause size={16}/> : <Play size={16}/>}</Button>
      <span>{seconds(Math.floor(time / 100_000) * 100_000)} / {seconds(span)} s</span>
      <input aria-label="Scrub preview" type="range" min={0} max={span || 1} step={1} value={Math.min(time, span)} disabled={!span} onChange={(event) => { setPlaying(false); setTime(Number(event.target.value)) }} />
      <select aria-label="Preview zoom" value={zoom} onChange={(event) => setZoom(event.target.value)}><option value="fit">Fit</option><option value="fill">Fill</option></select>
      <Button variant="ghost" size="icon-sm" aria-label="Fullscreen preview" onClick={() => {
        const action = document.fullscreenElement ? document.exitFullscreen() : screen.current?.requestFullscreen?.()
        void action?.catch(() => setError({ message: "Fullscreen is unavailable in this browser." }))
      }}><Maximize size={16}/></Button>
    </div>
    {(startingProxy || activeProxy) && <div className="proxy-status"><span role="status">Preparing preview proxy{proxy?.job.progress ? ` · ${proxy.job.progress}%` : "…"}</span>
      {activeProxy && <Button size="sm" variant="ghost" onClick={() => void stopProxy()} disabled={proxy?.job.stage === "Cancelling export"}>Cancel proxy</Button>}</div>}
    {(proxyError || proxy?.job.error) && <p role="alert" className="program-error">{proxyError || proxy?.job.error}</p>}
    {error.message && (!error.source || error.source === source) && <p role="alert" className="program-error">{error.message}</p>}
  </section>
}
