import { request, type ExportStatus, type RenderMode, type TimelineState } from "@/lib/projects"
import type { Region } from "@/lib/camera"

export const controls = [
  "brightness", "exposure", "contrast", "saturation", "temperature", "tint", "gamma",
  "highlights", "shadows", "black", "white", "red", "green", "blue", "sharpening",
] as const
export type Controls = Partial<Record<typeof controls[number], number>>
export const effects = [
  "vignette", "film-grain", "blur", "background-blur", "glow", "diffusion",
  "tint", "desaturate", "pixelate", "letterbox",
] as const

export type Grade = { clip_id?: string | null; controls: Controls; lut?: string | null; lut_intensity: number }
export type VisualEffect = {
  id: string; clip_id: string; kind: typeof effects[number]; start_us: number; end_us: number
  intensity: number; color: string; layer: number; keyframes: { offset_us: number; intensity: number }[]
}
export type Mask = {
  clip_id: string; kind: "rectangle" | "ellipse" | "person"; region: Region
  invert: boolean; feather: number; expansion: number
  segmentation: { interval_us: number; confidence: number; smoothing: number; fallback: "original" | "error" }
  background_color?: string | null; background_asset_id?: string | null
}
export type Depth = { kind: "text" | "motion"; element_id: string }
export type Visual = { grades: Grade[]; effects: VisualEffect[]; masks: Mask[]; behind: Depth[] }
export type VisualPreset = { id: string; controls: Controls | null; effects: string[] }
export type VisualAnalysis = {
  samples: number; exposure: number; contrast: number
  shadow_clipping: number; highlight_clipping: number; suggested: Controls
}
export type SegmentationJob = {
  id: string; clip_id: string; revision: number; status: "queued" | "running" | "succeeded" | "failed" | "cancelled"
  progress: number; samples: number; low_confidence_samples: number; cached: boolean; error?: string | null
}
export type PersonModel = { available: boolean; bytes: number; width: number; height: number; inference_threads: number; max_samples: number }

export const nameOf = (name: string) => name.replaceAll("-", " ").replace(/^./, (letter) => letter.toUpperCase())
const visualPath = (id: string) => `/${encodeURIComponent(id)}/visual`
const jobPath = (id: string, job: string) => visualPath(id) + "/segmentation/" + encodeURIComponent(job)
function post<T>(path: string, body: object, signal?: AbortSignal) {
  return request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal })
}

async function catalog<T>(resource: string, signal: AbortSignal): Promise<T> {
  const response = await fetch("/api/visual/" + resource, { signal, cache: "no-store" })
  if (!response.ok) throw new Error("The Visual Engine catalog could not load.")
  return response.json() as Promise<T>
}

export const colorPresets = (signal: AbortSignal) => catalog<VisualPreset[]>("colors", signal)
export const visualPresets = (signal: AbortSignal) => catalog<VisualPreset[]>("presets", signal)
export const personModel = (signal: AbortSignal) => catalog<PersonModel>("model", signal)
export const editVisual = (project: string, revision: number, edit: object, signal: AbortSignal) =>
  post<TimelineState>(visualPath(project) + "/edits", { revision, edit }, signal)
export const analyzeVisual = (project: string, clip: string, mode: RenderMode, signal: AbortSignal) =>
  request<VisualAnalysis>(visualPath(project) + "/analysis/" + encodeURIComponent(clip) + "?mode=" + mode, { signal })
export function importLut(project: string, file: File, signal: AbortSignal) {
  if (!file.name.toLowerCase().endsWith(".cube")) throw new Error("Choose a .cube LUT.")
  if (file.size > 3 * 1024 * 1024) throw new Error("LUT files are limited to 3 MiB.")
  return request<{ digest: string; size: number }>(visualPath(project) + "/luts", {
    method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file, signal,
  })
}
export const startSegmentation = (project: string, revision: number, mode: RenderMode, mask: Mask, signal: AbortSignal) =>
  post<SegmentationJob>(visualPath(project) + "/segmentation", { revision, mode, mask }, signal)
export const segmentationStatus = (project: string, job: string, signal: AbortSignal) =>
  request<SegmentationJob>(jobPath(project, job), { signal })
export const cancelSegmentation = (project: string, job: string) => post<SegmentationJob>(jobPath(project, job) + "/cancel", {})
export const maskPreviewUrl = (project: string, job: string) => "/api/projects" + jobPath(project, job) + "/mask"
export const startVisualPreview = (project: string, revision: number, mode?: RenderMode) =>
  post<ExportStatus>(visualPath(project) + "/preview", { revision, mode, baseline: false })
export const startVisualBaseline = (project: string, revision: number, mode?: RenderMode) =>
  post<ExportStatus>(visualPath(project) + "/preview", { revision, mode, baseline: true })

export const backgroundPresets = (signal: AbortSignal) =>
  catalog<Record<import("./background").Preset, import("./background").Background>>("backgrounds", signal)
