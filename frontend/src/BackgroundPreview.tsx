import { useEffect, useRef, type RefObject } from "react"
import { assetUrl } from "@/lib/projects"
import type { Background } from "@/lib/background"

type Picture = HTMLImageElement | HTMLVideoElement

function paint(canvas: HTMLCanvasElement, buffer: HTMLCanvasElement, video: HTMLVideoElement, custom: Picture | null, bg: Background) {
  const ctx = canvas.getContext("2d")
  const back = buffer.getContext("2d")
  if (!ctx || !back || video.readyState < 2 || !video.videoWidth) return
  const {width, height} = canvas
  const source = custom ?? video
  const sw = source instanceof HTMLVideoElement ? source.videoWidth : source.naturalWidth
  const sh = source instanceof HTMLVideoElement ? source.videoHeight : source.naturalHeight
  if (!sw || !sh || (source instanceof HTMLVideoElement && source.readyState < 2)) return

  ctx.fillStyle = "black"
  ctx.fillRect(0, 0, width, height)
  ctx.save()
  ctx.globalAlpha = bg.opacity
  const tone = `brightness(${bg.brightness}) saturate(${bg.saturation})`
  if (bg.mode === "solid" || bg.mode === "gradient") {
    const gradient = ctx.createLinearGradient(0, 0, 0, height)
    gradient.addColorStop(0, bg.color)
    gradient.addColorStop(1, bg.mode === "gradient" ? bg.color_end : bg.color)
    ctx.filter = tone
    ctx.fillStyle = gradient
    ctx.fillRect(0, 0, width, height)
  } else {
    const blur = bg.mode === "fill" ? 0 : bg.blur
    const factor = blur >= 25 ? 4 : blur >= 8 ? 2 : 1
    const w = Math.round(width / factor)
    const h = Math.round(height / factor)
    const sigma = blur * w * .00055
    const pad = Math.ceil(3 * sigma)
    if (buffer.width !== w + pad * 2 || buffer.height !== h + pad * 2) {
      buffer.width = w + pad * 2
      buffer.height = h + pad * 2
    }
    const cover = Math.max(w / sw, h / sh) * bg.zoom
    back.fillStyle = "black"
    back.fillRect(0, 0, buffer.width, buffer.height)
    back.save()
    back.translate(pad, pad)
    if (bg.mode === "mirror") {
      back.translate(w, 0)
      back.scale(-1, 1)
    }
    const x = (w - sw * cover) * (bg.mode === "mirror" ? 1-bg.x : bg.x)
    back.drawImage(source, x, (h - sh * cover) * bg.y, sw * cover, sh * cover)
    back.restore()
    // Extend edge pixels through the Gaussian kernel so the frame never fades to black.
    if (pad) {
      back.drawImage(buffer, pad, pad, w, 1, pad, 0, w, pad)
      back.drawImage(buffer, pad, h+pad-1, w, 1, pad, h+pad, w, pad)
      back.drawImage(buffer, pad, 0, 1, buffer.height, 0, 0, pad, buffer.height)
      back.drawImage(buffer, w+pad-1, 0, 1, buffer.height, w+pad, 0, pad, buffer.height)
    }
    ctx.filter = `blur(${sigma*width/w}px) ${tone}`
    ctx.drawImage(buffer, -pad*width/w, -pad*height/h, buffer.width*width/w, buffer.height*height/h)
  }
  ctx.restore()

  const fit = Math.min(width / video.videoWidth, height / video.videoHeight) * bg.scale
  const fw = video.videoWidth * fit
  const fh = video.videoHeight * fit
  const x = (width-fw) * bg.foreground_x
  const y = (height-fh) * bg.foreground_y
  ctx.save()
  ctx.beginPath()
  ctx.roundRect(x, y, fw, fh, Math.min(bg.radius * width, fw/2, fh/2))
  if (bg.shadow) {
    ctx.shadowColor = `rgba(0,0,0,${bg.shadow})`
    ctx.shadowBlur = width*.07
    ctx.fill()
    ctx.shadowBlur = 0
  }
  ctx.clip()
  ctx.filter = `contrast(${bg.contrast})`
  ctx.drawImage(video, x, y, fw, fh)
  if (bg.border) {
    ctx.filter = "none"
    ctx.strokeStyle = bg.border_color
    ctx.lineWidth = 2 * width * bg.border
    ctx.stroke()
  }
  ctx.restore()
}

type Props = {
  video: RefObject<HTMLMediaElement | null>
  background: Background
  project: string
  time: number
  playing: boolean
  width: number
}

export default function BackgroundPreview({video, background, project, time, playing, width}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const custom = useRef<HTMLVideoElement | HTMLImageElement | null>(null)
  const url = background.mode==="still" ? `/api/projects/${project}/assets/${background.asset_id}/thumbnail?at_us=${background.still_us??0}` : background.asset_id ? assetUrl(project,background.asset_id) : undefined
  useEffect(() => {
    const media = custom.current
    if (!(media instanceof HTMLVideoElement)) return
    const sync = () => {
      if (!media.duration) return
      const target = (time / 1e6) % media.duration
      if (Math.abs(media.currentTime-target) > (playing ? .08 : .001)) media.currentTime = target
    }
    sync()
    media.addEventListener("loadedmetadata", sync)
    return () => media.removeEventListener("loadedmetadata", sync)
  }, [time, playing, url])
  useEffect(() => {
    const media = custom.current
    if (media instanceof HTMLVideoElement) {
      if (playing) void media.play().catch(() => {})
      else media.pause()
    }
  }, [playing, url])

  useEffect(() => {
    const source = video.current
    const output = canvas.current
    if (!(source instanceof HTMLVideoElement) || !output) return
    const back = custom.current
    const buffer = document.createElement("canvas")
    const draw = () => paint(output, buffer, source, back, background)
    const events = ["loadeddata","seeked","load"]
    if (!("requestVideoFrameCallback" in source)) events.push("timeupdate")
    for (const event of events) {
      source.addEventListener(event, draw)
      back?.addEventListener(event, draw)
    }
    draw()
    let frame = 0
    const tick = () => {
      draw()
      frame = source.requestVideoFrameCallback(tick)
    }
    if (source.requestVideoFrameCallback) frame = source.requestVideoFrameCallback(tick)
    return () => {
      if (frame) source.cancelVideoFrameCallback(frame)
      for (const event of events) {
        source.removeEventListener(event, draw)
        back?.removeEventListener(event, draw)
      }
    }
  }, [background, video, width, url])
  return <>
    {url && (background.mode === "image" || background.mode === "still"
      ? <img hidden alt="" ref={node => {custom.current=node}} src={url}/>
      : <video hidden ref={node => {custom.current=node}} src={url} muted playsInline loop preload="auto"/>)}
    <canvas ref={canvas} width={width} height={width*16/9} aria-label="Background composition" className="absolute inset-0 size-full"/>
  </>
}
