import { aspects, defaultRegion, outputSize, type Aspect, type CameraEffect } from "./camera"
import type { Clip, Project, Timeline } from "./projects"
import type { Background } from "./background"

export type Size = { width: number; height: number }
export const modes = {
  inherit: "Auto · template",
  fit: "Fit",
  fill: "Fill",
  manual: "Manual",
  smart: "Smart Crop",
  stretch: "Stretch",
}
export type Frame = { mode: keyof typeof modes; scale: number; x: number; y: number }
export type Ratio = Aspect | "original" | "custom"
export type Canvas = {
  aspect: Ratio
  edge?: 720 | 1080 | null
  width?: number | null
  height?: number | null
  framing: Frame
}
export type Change = {
  canvas?: Canvas
  clip_id?: string
  framing?: Frame
  reset?: boolean
  background?: Background
  clear_background?: boolean
}
export const centered: Frame = { mode: "inherit", scale: 1, x: 0, y: 0 }
export const ratios: Ratio[] = [
  "original",
  "9:16",
  "16:9",
  "1:1",
  "4:5",
  "2:3",
  "3:2",
  "4:3",
  "21:9",
  "custom",
]
export const labels: Record<Ratio, string> = {
  original: "Original",
  custom: "Custom",
  "9:16": "Shorts, Reels, TikTok",
  "16:9": "YouTube",
  "1:1": "Square",
  "4:5": "Instagram",
  "2:3": "Portrait",
  "3:2": "Landscape",
  "4:3": "Classic",
  "21:9": "Cinema",
}
export function dimensions(c: Canvas, source: Size): Size {
  if (c.aspect === "custom") return { width: c.width!, height: c.height! }
  if (c.aspect === "original") {
    const { width: w, height: h } = source
    const k = Math.min(
      c.edge ? c.edge / Math.min(w, h) : 1,
      3840 / Math.max(w, h),
      Math.sqrt(8294400 / (w * h)),
    )
    return {
      width: Math.max(2, Math.floor((w * k + 1e-7) / 2) * 2),
      height: Math.max(2, Math.floor((h * k + 1e-7) / 2) * 2),
    }
  }
  const [a, b] = (c.aspect === "21:9" ? "7:3" : c.aspect).split(":").map(Number)
  const unit = 2 * Math.round((c.edge ?? 1080) / Math.min(a, b) / 2)
  return { width: a * unit, height: b * unit }
}
export function projectCanvas(project: Project, timeline?: Timeline) {
  const base = project.settings.resolution
  const first = timeline?.tracks[0]?.clips
    .slice()
    .sort((a, b) => a.timeline_start_us - b.timeline_start_us)
    .find((c) => project.assets.some((a) => a.id === c.asset_id && a.kind === "video"))
  const original = project.assets.find((a) => a.id === first?.asset_id)?.resolution ?? base
  const vertical = timeline?.background ?? timeline?.production
  const size = vertical
    ? { width: vertical.width, height: (vertical.width * 16) / 9 }
    : outputSize(base, timeline?.output_aspect_ratio)
  const preset = aspects.find((key) => {
    const [a, b] = key.split(":").map(Number)
    return a * size.height === b * size.width
  })
  const short = Math.min(size.width, size.height)
  const fallback: Canvas =
    preset && (short === 720 || short === 1080)
      ? { aspect: preset, edge: short, framing: centered }
      : { aspect: "custom", ...size, framing: centered }
  const canvas = timeline?.canvas ?? fallback
  return { original, canvas, ...dimensions(canvas, original) }
}
export function ratioChange(c: Canvas, aspect: Ratio): Canvas {
  if (aspect === "custom") return { aspect, framing: c.framing, width: 1080, height: 1080 }
  return { aspect, framing: c.framing, edge: aspect === "original" ? null : (c.edge ?? 1080) }
}
export function draftTimeline(t: Timeline, update: Change): Timeline {
  const result = { ...t }
  if (update.canvas) result.canvas = update.canvas
  if (update.background || update.clear_background) result.background = update.background
  if (update.clip_id)
    result.tracks = t.tracks.map((track) => ({
      ...track,
      clips: track.clips.map((c) => (c.id === update.clip_id ? { ...c, framing: update.framing } : c)),
    }))
  return result
}
export function frameCamera(
  frame: Frame,
  camera: CameraEffect | undefined,
  clip?: Clip,
): CameraEffect | undefined {
  if (frame.mode === "inherit" || camera?.framing === "split") return camera
  if (frame.mode === "smart" && clip?.subject_path) return clip.subject_path
  if (!camera || frame.mode === "manual" || frame.mode === "stretch") return undefined
  if (frame.mode === "fit") return { ...camera, framing: "fit", region: defaultRegion }
  if (frame.mode === "smart" && ["face", "subject"].includes(camera.framing)) return camera
  return {
    ...camera,
    framing: "center",
    transform: { ...camera.transform, x: 0.5, y: 0.5 },
    keyframes: camera.keyframes.map((k) => ({ ...k, x: 0.5, y: 0.5 })),
  }
}
// The template reserves the remaining vertical space for the showcase header.
export function showcaseWindow(canvas: Size, source: Size, fit: boolean, window: number): Size {
  const basis = fit ? source : canvas
  const ratio = basis.width / basis.height
  const scale = Math.min(canvas.width / ratio, canvas.height * 0.74) * window
  return {
    width: Math.max(4, Math.round((scale * ratio) / 4) * 4),
    height: Math.max(4, Math.round(scale / 4) * 4),
  }
}
export function manualRect(frame: Frame, source: Size, size: Size) {
  const scale = Math.min(size.width / source.width, size.height / source.height) * frame.scale
  const width = Math.max(2, Math.round((source.width * scale) / 2) * 2),
    height = Math.max(2, Math.round((source.height * scale) / 2) * 2)
  return {
    width,
    height,
    x: Math.round(((size.width - width) / 2 + frame.x * size.width) / 2) * 2,
    y: Math.round(((size.height - height) / 2 + frame.y * size.height) / 2) * 2,
  }
}

export function shortCanvas(s: import("./clipping").Short): Canvas {
  if (s.canvas) return s.canvas
  const width: number = s.output?.width ?? 720
  return width === 720 || width === 1080
    ? { aspect: "9:16", edge: width, framing: centered }
    : { aspect: "custom", width, height: (width * 16) / 9, framing: centered }
}
