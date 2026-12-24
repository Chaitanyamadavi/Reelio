import { request, type MediaAsset } from "@/lib/projects"

export type Analysis = {
  id: string; status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted"
  stage: string; progress: number; total_chunks: number; completed_chunks: number
  speech_unavailable?:boolean; sampled_faces?: boolean; candidate_revision: number; error: string | null
}

export type Recommendation = {
  rank?: number; title?: string; description?: string; hook?: string; notes?: string; style?: string
  source: "user" | "external_agent"
}

export type Candidate = {
  id: string; asset_id: string; start_us: number; end_us: number
  lower_confidence?: boolean; moment_us?: number; excerpt: string; score: number; components: Record<string, number>
  explanations: string[]; selected: boolean; recommendation?: Recommendation | null
  origin: "heuristic" | "custom"
}

export type Page<T> = { items: T[]; next_offset: number | null }
export type Candidates = Page<Candidate> & { revision: number }
export type Cue = { asset_id: string; cue: { text: string; start_us: number; end_us: number }; question: boolean; paragraph: number }
export type Style = {
  name: string; target_duration_us: number; captions: string | null; caption_y: number; cut: string
  camera: string; camera_intensity: number; normalize: boolean; denoise: boolean; grade: string | null
  motion_intensity: number; opening: boolean; closing: boolean; behind_subject: boolean
  background_blur: boolean; transitions: boolean; sound_effects: boolean
}
export type StyleEntry = { id: string; style: Style }
export type Variant = "vertical" | "horizontal"
export type Layout = { showcase?: import("./shortTemplates").Showcase | null; facecam_id?:string | null; framing: "timeline" | "fit" | "fill" | "split"; x: number; y: number; caption_y?: number | null }
export type Short = {
  canvas?: import('./canvas').Canvas
  recipe?:import("./shortTemplates").EditRecipe | null
  beat_cuts_us?:number[]
  speed_ramps?:number
  analysis_id?: string | null
  template_id?:string; background?: import("./background").Background | null; output?:{width:720|1080}
  asset_id?: string; captioned?: boolean; removed_us?: number
  template?:string; moment_us?:number; proposal_revision?:number|null
  duration_us?:number | null; footage_us?:number | null; minimum_us?: number; thumbnail_us?:number | null; review?: "pending" | "approved" | "rejected"; start_us?: number | null; end_us?: number | null
  layouts?: Partial<Record<Variant, Layout>>; project_id: string; name: string; revision: number; candidate_id: string; title?: string; description?: string }
export type Batch = {
  id: string; items: {
    project_id: string; name: string; revision: number; status: Analysis["status"];
    progress: number; stage: string | null; error: string | null; thumbnail_url?: string | null
  }[]
}
type Upload = { id: string; offset: number; size: number; asset: MediaAsset | null }

export const clippingRoot = (id: string) => `/${id}/clipping`
export function clippingRequest<T>(id: string, path: string, options?: RequestInit) {
  return request<T>(clippingRoot(id) + path, options)
}
export function clippingSend<T>(id: string, path: string, body: object, method = "POST", signal?: AbortSignal) {
  return clippingRequest<T>(id, path, {
    method, signal, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  })
}

const chunk = 8 * 1024 * 1024

export async function uploadLongRecording(
  projectId: string, file: File, signal: AbortSignal, initial: boolean, onProgress: (p: number) => void,
) {
  const first = new Uint8Array(await file.slice(0, 65536).arrayBuffer())
  const last = new Uint8Array(await file.slice(-65536).arrayBuffer())
  const samples = new Uint8Array(first.length + last.length)
  samples.set(first)
  samples.set(last, first.length)
  const fingerprint = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", samples)), (byte) => byte.toString(16).padStart(2, "0")).join("")
  const key = `reelio:upload:${projectId}:${file.name}:${file.size}:${file.lastModified}:${fingerprint}`
  let id = localStorage.getItem(key)
  if (!id) {
    id = crypto.randomUUID()
    localStorage.setItem(key, id)
  }
  let current = await clippingSend<Upload>(projectId, "/uploads", {
    id, filename: file.name, size: file.size, initialize_timeline: initial,
  }, "POST", signal)
  while (current.offset < file.size) {
    onProgress(current.offset / file.size)
    current = await clippingRequest<Upload>(projectId, `/uploads/${id}?offset=${current.offset}`, {
      method: "PATCH", signal, headers: {"Content-Type": "application/octet-stream"},
      body: file.slice(current.offset, current.offset + chunk),
    })
  }
  const result = current.asset ? current : await clippingSend<Upload>(projectId, `/uploads/${id}/complete`, {}, "POST", signal)
  localStorage.removeItem(key)
  if (!result.asset) throw new Error("The recording import did not finish.")
  onProgress(1)
  return result.asset
}

function subtitleTime(value: string) {
  const match = /^(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})$/.exec(value)
  if (!match) throw new Error("Use standard SRT or WebVTT timestamps.")
  return ((Number(match[1] ?? 0) * 60 + Number(match[2])) * 60 + Number(match[3])) * 1_000_000 + Number(match[4]) * 1000
}

export function transcriptCues(filename: string, input: string): unknown[] {
  if (filename.toLowerCase().endsWith(".json")) {
    const payload = JSON.parse(input)
    const cues = Array.isArray(payload) ? payload : payload?.cues ?? payload?.segments
    if (!Array.isArray(cues)) throw new Error("A JSON transcript needs a cues array.")
    return cues.map(({ text, start_us, end_us, words = [] }) => ({ text, start_us, end_us, words }))
  }
  const cues = input.trim().split(/\r?\n\s*\r?\n/).flatMap((block) => {
    const lines = block.split(/\r?\n/)
    const timestamp = lines.findIndex((line) => line.includes("-->"))
    if (timestamp === -1) return []
    const [start, end] = lines[timestamp].split(/\s+-->\s+/)
    const text = lines.slice(timestamp + 1).join(" ").replace(/<[^>]*>/g, "").trim()
    return text ? [{ text, start_us: subtitleTime(start.trim()), end_us: subtitleTime(end.trim().split(/\s+/)[0]) }] : []
  })
  if (!cues.length) throw new Error("This subtitle file contains no timed cues.")
  return cues
}
