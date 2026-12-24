type Resolution = { width: number; height: number }
type FrameRate = { numerator: number; denominator: number }

export type ProjectSummary = {
  id: string
  name: string
  created_at: string
  updated_at: string
}

export type MediaAsset = {
  id: string
  filename: string
  kind: "video" | "audio" | "image"
  duration_us: number | null
  resolution: Resolution | null
  frame_rate: FrameRate | null
  video_codec: string | null
  audio_codec: string | null
  has_audio: boolean
}

export type Project = ProjectSummary & {
  settings: { resolution: Resolution; frame_rate: FrameRate }
  assets: MediaAsset[]
  timeline: Timeline
}

export class ProjectRequestError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/projects${path}`, { cache: "no-store", ...options })
  if (!response.ok) {
    const body: { detail?: unknown } | null = await response.json().catch(() => null)
    throw new ProjectRequestError(
      response.status,
      typeof body?.detail === "string" ? body.detail : `Request failed (${response.status}).`,
    )
  }
  return response.json() as Promise<T>
}

export function listProjects(signal: AbortSignal) {
  return request<ProjectSummary[]>("", { signal })
}

export function loadProject(id: string, signal?: AbortSignal) {
  return request<Project>(`/${encodeURIComponent(id)}`, { signal })
}

export function createProject(name: string, settings?: Partial<Project["settings"]>) {
  return postJson<Project>("", { name, settings })
}

export function assetUrl(projectId: string, assetId: string) {
  return `/api/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/content`
}

export function importAsset(projectId: string, file: File, signal?: AbortSignal, initialize = false) {
  const query = new URLSearchParams({ filename: file.name })
  if (initialize) query.set("initialize_timeline", "true")
  return request<MediaAsset>(`/${encodeURIComponent(projectId)}/assets?${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file, signal,
  })
}

export type Clip = {
  framing?:import('./canvas').Frame
  subject_path?: import('./camera').CameraEffect
  id: string
  asset_id: string
  source_start_us: number
  source_end_us: number
  timeline_start_us: number
}

type Track = { id: string; name: string; clips: Clip[] }
export type Timeline = {
  canvas?: import('./canvas').Canvas
  production?:{recipe?: import("./shortTemplates").EditRecipe|null;key:string; width:720|1080; layout?:import("./clipping").Layout}
  background?: import("@/lib/background").Background
  tracks: Track[]
  scenes?: import("@/lib/scene").Scene[]
  brand?: import("@/lib/scene").Brand
  storyboard?: import("@/lib/scene").Storyboard
  audio?: import("@/lib/audio").AudioMix
  camera?: import("@/lib/camera").CameraEffect[]
  visual?: import("@/lib/visual").Visual
  output_aspect_ratio?: import("@/lib/camera").Aspect
  transitions?: { id: string }[]
  text?: { words?: {text:string; start_us:number; end_us:number}[]; id: string; start_us: number; end_us: number; asset_id: string | null; text: string; style: import("@/lib/typography").TextStyle }[]
  motion?: import("@/lib/motion").MotionElement[]
}
export type TimelineState = {
  timeline: Timeline
  revision: number
  can_undo: boolean
  can_redo: boolean
}

export type CutEdit =
  | { operation: "add"; asset_id: string; track_id?: string; source_end_us?: number }
  | { operation: "trim"; clip_id: string; source_start_us: number; source_end_us: number }
  | { operation: "split"; clip_id: string; timeline_time_us: number }
  | { operation: "move"; clip_id: string; timeline_start_us: number }
  | { operation: "delete" | "ripple_delete"; clip_id: string }

export type RenderMode = "eco" | "balanced" | "performance"

export type ExportStatus = {
  id: string
  revision: number
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled"
  progress?: number
  stage?: string | null
  preview?: boolean
  error: string | null
}

function postJson<T>(path: string, body: object) {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
}

export function loadTimeline(id: string, signal: AbortSignal) {
  return request<TimelineState>(`/${encodeURIComponent(id)}/timeline/state`, { signal })
}

export function editTimeline(id: string, revision: number, edit: CutEdit | "undo" | "redo") {
  const path = `/${encodeURIComponent(id)}/timeline`
  return typeof edit === "string"
    ? postJson<TimelineState>(`${path}/${edit}`, { revision })
    : postJson<TimelineState>(`${path}/edits`, { revision, edit })
}

function exportPath(id: string, jobId: string) {
  return `/${encodeURIComponent(id)}/exports/${encodeURIComponent(jobId)}`
}

export function startExport(id: string, revision: number, mode?: RenderMode, canvas?:import('./canvas').Canvas) {
  return postJson<ExportStatus>(`/${encodeURIComponent(id)}/exports`, { revision, mode,canvas })
}

export function startAudioPreview(id: string, revision: number, mode?: RenderMode) {
  return postJson<ExportStatus>(`/${encodeURIComponent(id)}/audio/preview`, { revision, mode })
}

export function startMotionPreview(id: string, revision: number, mode?: RenderMode) {
  return postJson<ExportStatus>("/" + encodeURIComponent(id) + "/motion/preview", { revision, mode })
}

export function startCameraPreview(id: string, revision: number, mode?: RenderMode) {
  return postJson<ExportStatus>(`/${encodeURIComponent(id)}/camera/preview`, { revision, mode })
}

export function exportStatus(id: string, jobId: string, signal: AbortSignal) {
  return request<ExportStatus>(exportPath(id, jobId), { signal })
}

export function exportVideoUrl(id: string, jobId: string) {
  return `/api/projects${exportPath(id, jobId)}/video`
}

export function cancelExport(id: string, jobId: string) {
  return postJson<ExportStatus>(`${exportPath(id, jobId)}/cancel`, {})
}

export function latestExport(id: string, signal: AbortSignal) {
  return request<ExportStatus>(`/${encodeURIComponent(id)}/exports`, { signal })
}

export function createSourceProxy(id: string, assetId: string, revision: number, mode: RenderMode) {
  return postJson<ExportStatus>(`/${encodeURIComponent(id)}/assets/${encodeURIComponent(assetId)}/proxy`, { revision, mode })
}
