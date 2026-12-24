import { useEffect, useRef, type RefObject } from "react"
import {cameraPose, type CameraEffect} from "@/lib/camera"
import { assetUrl } from "@/lib/projects"
import {manualRect,type Frame} from "@/lib/canvas"
import type { Background } from "@/lib/background"

type Picture = HTMLImageElement | HTMLVideoElement

function paint(canvas: HTMLCanvasElement, buffer: HTMLCanvasElement, video: HTMLVideoElement, custom: Picture | null, outputWidth:number, bg?: Background, frame?:Frame,split?:boolean,camera?:CameraEffect) {
  const ctx = canvas.getContext("2d")
  const back = buffer.getContext("2d")
  if (!ctx || !back || video.readyState < 2 || !video.videoWidth) return
  const {width, height} = canvas
  const pose=camera?.keyframes.length?cameraPose(camera,video.currentTime*1e6):undefined
  if(split){
    ctx.save()
    if(pose){
      ctx.translate(width/2,height/2)
      ctx.scale(pose.zoom,pose.zoom)
      ctx.translate(-width/2,-height/2)
    }
    const landscape=video.videoWidth>=video.videoHeight
    const w=width<height?width:width/2,h=width<height?height/2:height
    const sw=video.videoWidth/(landscape?2:1),sh=video.videoHeight/(landscape?1:2)
    const scale=Math.max(w/sw,h/sh)
    for(const i of [0,1])ctx.drawImage(video,(landscape?i*sw:0)+(sw-w/scale)/2,(landscape?0:i*sh)+(sh-h/scale)/2,w/scale,h/scale,i*(width-w),i*(height-h),w,h)
    ctx.restore()
    return
  }
  if(!bg)return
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
  const k=width/outputWidth
  const rect=frame?.mode==="manual"?manualRect(frame,{width:video.videoWidth,height:video.videoHeight},{width:outputWidth,height:Math.round(height/k)}):undefined
  const fw = rect?rect.width*k:video.videoWidth * fit
  const fh = rect?rect.height*k:video.videoHeight * fit
  const x = rect?rect.x*k:(width-fw) * bg.foreground_x
  const y = rect?rect.y*k:(height-fh) * bg.foreground_y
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
  if(pose && camera && pose.zoom!==1){
    const offset=(value:number,anchor:number)=>Math.min(1-1/pose.zoom,Math.max(0,value-anchor/pose.zoom))
    ctx.drawImage(video,offset(pose.x,camera.anchor_x)*video.videoWidth,offset(pose.y,camera.anchor_y)*video.videoHeight,video.videoWidth/pose.zoom,video.videoHeight/pose.zoom,x,y,fw,fh)
  } else ctx.drawImage(video, x, y, fw, fh)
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
  background?: Background
  aspect?: number
  split?:boolean
  outputWidth:number
  camera?:CameraEffect
  frame?:Frame
  project: string
  time: number
  playing: boolean
  width: number
}

export default function BackgroundPreview({video, background, project, time, playing, width, outputWidth, camera, aspect=9/16,split,frame:framing}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const custom = useRef<HTMLVideoElement | HTMLImageElement | null>(null)
  const url = background?.mode==="still" ? `/api/projects/${project}/assets/${background.asset_id}/thumbnail?at_us=${background.still_us??0}` : background?.asset_id ? assetUrl(project,background.asset_id) : undefined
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
    const draw = () => paint(output, buffer, source, back, outputWidth, background,framing,split,camera)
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
  }, [background, video, width, url,framing,aspect,split,outputWidth,camera])
  return <>
    {url && background && (background.mode === "image" || background.mode === "still"
      ? <img hidden alt="" ref={node => {custom.current=node}} src={url}/>
      : <video hidden ref={node => {custom.current=node}} src={url} muted playsInline loop preload="auto"/>)}
    <canvas ref={canvas} width={width} height={Math.max(1,Math.round(width/aspect))} aria-label="Background composition" className="absolute inset-0 size-full"/>
  </>
}
