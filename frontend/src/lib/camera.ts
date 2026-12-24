import type { CSSProperties } from "react"
import { request, type RenderMode, type TimelineState } from "@/lib/projects"

export const aspects = ["16:9", "9:16", "1:1", "4:5","2:3","3:2","4:3","21:9"] as const
export type Aspect = (typeof aspects)[number]
export type Framing = "fit" | "center" | "face" | "subject" | "manual" | "split"
export type Region = { x: number; y: number; width: number; height: number }
export type Pose = { x: number; y: number; zoom: number; rotation: number }
export type Ease = "linear" | "ease_in" | "ease_out" | "ease_in_out"
export type CameraKeyframe = Pose & { offset_us: number; easing: Ease }
export type CameraEffect = {
  id: string; clip_id: string; start_us: number; end_us: number; framing: Framing; region: Region
  transform: Pose; anchor_x: number; anchor_y: number; safe_margin: number; keyframes: CameraKeyframe[]
  tracking?: TrackingSettings | null
}
export type TrackingSettings = { analysis_id: string; subject_id: number; confidence: number; smoothing: number }
export type TrackingJob = {
  id: string; asset_id: string; status: "queued" | "running" | "succeeded" | "failed" | "cancelled"
  start_us: number; end_us: number; interval_us: number
  stage: string; progress: number; method: "face" | "region"; error: string | null
  subjects: { id: number; samples: number; confidence: number; initial_box: Region }[]
}
export const defaultRegion: Region = { x: 0, y: 0, width: 1, height: 1 }
export const defaultPose: Pose = { x: 0.5, y: 0.5, zoom: 1, rotation: 0 }
export const easings: Ease[] = ["linear", "ease_in", "ease_out", "ease_in_out"]
export const movements = [
  ["punch-in", "Punch in"], ["punch-out", "Punch out"], ["slow-zoom", "Slow zoom"],
  ["horizontal-pan", "Horizontal pan"], ["vertical-pan", "Vertical pan"], ["focus-shift", "Focus shift"],
  ["ken-burns", "Ken Burns"], ["impact-shake", "Subtle impact"], ["return", "Smooth return"],
] as const

type Resolution = { width: number; height: number }

export function outputSize(base: Resolution, aspect?: Aspect | null) {
  if (!aspect) return base
  const [w, h] = (aspect==="21:9"?"7:3":aspect).split(":").map(Number)
  const units = Math.max(2, 2 * Math.floor(Math.min(Math.max(base.width, base.height) / Math.max(w, h), Math.min(base.width, base.height) / Math.min(w, h)) / 2))
  return { width: w * units, height: h * units }
}

export function cameraPose(effect: CameraEffect, sourceTime: number): Pose {
  const time = sourceTime - effect.start_us
  if (time < 0 || sourceTime >= effect.end_us) return effect.transform
  let previous: Pose = effect.transform
  let offset = 0
  for (const key of effect.keyframes) {
    if (key.offset_us > time) {
      const t = (time - offset) / (key.offset_us - offset)
      const p = key.easing === "ease_in" ? t * t : key.easing === "ease_out" ? 1 - (1 - t) ** 2
        : key.easing === "ease_in_out" ? t * t * (3 - 2 * t) : t
      const mix = (a: number, b: number) => a * (1 - p) + b * p
      return { x: mix(previous.x, key.x), y: mix(previous.y, key.y), zoom: mix(previous.zoom, key.zoom), rotation: mix(previous.rotation, key.rotation) }
    }
    previous = key
    offset = key.offset_us
  }
  return previous
}

export function cameraPicture(effect: CameraEffect, source: Resolution, output: Resolution, clock: number): CSSProperties {
  const { x, y, zoom, rotation } = cameraPose(effect, clock)
  const region = effect.region
  const ratio = output.width / output.height
  const rw = region.width * source.width
  const rh = region.height * source.height
  const left = region.x * source.width
  const top = region.y * source.height
  const angle = Math.abs(rotation) * Math.PI / 180
  const safety = rotation ? (Math.cos(angle) + Math.max(ratio, 1 / ratio) * Math.sin(angle)) * 1.02 : 1
  const bound = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value))
  const fitting = effect.framing === "fit"
  let cw: number, ch: number, cx: number, cy: number
  if (fitting) {
    const factor = Math.min(output.width / rw, output.height / rh)
    cw = output.width / factor
    ch = output.height / factor
    const dx = left - (cw - rw) / 2, dy = top - (ch - rh) / 2
    cx = bound(dx + x * cw - effect.anchor_x * cw / zoom, dx, dx + cw - cw / zoom)
    cy = bound(dy + y * ch - effect.anchor_y * ch / zoom, dy, dy + ch - ch / zoom)
  } else {
    cw = Math.min(rw, rh * ratio)
    ch = Math.min(rh, rw / ratio)
    const baseX = bound(x * source.width - effect.anchor_x * cw, left, left + rw - cw)
    const baseY = bound(y * source.height - effect.anchor_y * ch, top, top + rh - ch)
    cx = bound(x * source.width - effect.anchor_x * cw / zoom, baseX, baseX + cw - cw / zoom)
    cy = bound(y * source.height - effect.anchor_y * ch / zoom, baseY, baseY + ch - ch / zoom)
  }
  cx += (cw / zoom - cw / (zoom * safety)) / 2
  cy += (ch / zoom - ch / (zoom * safety)) / 2
  cw /= zoom * safety
  ch /= zoom * safety
  const clip = fitting && region.width < 1 || fitting && region.height < 1
    ? `inset(${100 * region.y}% ${100 * (1 - region.x - region.width)}% ${100 * (1 - region.y - region.height)}% ${100 * region.x}%)` : undefined
  return { inset: "auto", width: `${source.width / cw * 100}%`, height: `${source.height / ch * 100}%`,
    left: `${-cx / cw * 100}%`, top: `${-cy / ch * 100}%`, objectFit: "fill", clipPath: clip,
    transform: `rotate(${rotation}deg)`, transformOrigin: `${(cx + cw / 2) / source.width * 100}% ${(cy + ch / 2) / source.height * 100}%` }
}

const cameraPath = (id: string) => `/${encodeURIComponent(id)}/camera`
function post<T>(path: string, body: object, signal?: AbortSignal) {
  return request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal })
}

export const editCamera = (id: string, revision: number, edit: object, signal?: AbortSignal) =>
  post<TimelineState>(cameraPath(id) + "/edits", { revision, edit }, signal)

export const startTracking = (id: string, body: {
  asset_id: string; start_us: number; end_us: number; interval_us: number; mode: RenderMode; region?: Region
}, signal: AbortSignal) => post<TrackingJob>(cameraPath(id) + "/tracking", body, signal)

export const trackingStatus = (id: string, jobId: string, signal: AbortSignal) =>
  request<TrackingJob>(cameraPath(id) + "/tracking/" + encodeURIComponent(jobId), { signal })

export const cancelTracking = (id: string, jobId: string) =>
  post<TrackingJob>(cameraPath(id) + "/tracking/" + encodeURIComponent(jobId) + "/cancel", {})
