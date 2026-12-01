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
  timeline: { tracks: unknown[] }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/projects${path}`, { cache: "no-store", ...options })
  if (!response.ok) {
    const body: { detail?: unknown } | null = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${response.status}).`)
  }
  return response.json() as Promise<T>
}

export function listProjects(signal: AbortSignal) {
  return request<ProjectSummary[]>("", { signal })
}

export function loadProject(id: string) {
  return request<Project>(`/${encodeURIComponent(id)}`)
}

export function createProject(name: string) {
  return request<Project>("", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  })
}

export function importAsset(projectId: string, file: File) {
  const query = new URLSearchParams({ filename: file.name })
  return request<MediaAsset>(`/${encodeURIComponent(projectId)}/assets?${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  })
}
