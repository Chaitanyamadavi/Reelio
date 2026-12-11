import { ProjectRequestError } from "@/lib/projects"

export type Brief = {
  objective: string
  sources: string[]
  references: string[]
  duration_us: number
  audience: string
  content: string
  pace: string
  format: { aspect: string; resolution?: { width: number; height: number } | null; frame_rate?: { numerator: number; denominator: number } }
}
export type Stage = { id: string; title: string; approval: boolean; expected: string; action: { kind: string } }
export type Plan = { id: string; target_revision: number; stages: Stage[]; brief: Brief; profile_id?: string | null }
export type Profile = { id: string; name: string; revision: number; average_shot_us?: number; provenance?: string }
export type Finding = { level: string; check: string; message: string }
export type Compatibility = { supported: string[]; approximated: string[]; unsupported: string[] }
export type Comparison = {
  reference_average_shot_us: number; authored_average_shot_us: number | null
  reference_audio_rms_dbfs: number | null; render_audio_rms_dbfs: number | null
  reference_colours: string[]; render_colours: string[]
}
export type Validation = {
  valid: boolean; duration_us: number; edit_count: number; stage_count: number; findings: Finding[];
  compatibility: Compatibility | null
}
export type Render = {
  id: string; preview: boolean; revision: number; status: string
  report: null | {
    resolution: { width: number; height: number }; duration_us: number; frame_rate: string; frames: number | null
    clipped_samples: number; audio_offset_us: number | null; audio_duration_us: number | null; findings: Finding[]
    frames_available: { index: number; time_us: number }[]
  }
}
export type Receipt = {
  stage_id: string; status: string; approved: boolean; progress?: number; detail: string; revision: number | null
  shorts: { project_id: string; name: string }[]; batch_id: string | null
}
export type Status = {
  session_id: string; revision: number; plan_id: string | null; version: number; status: string;
  detail: string; receipts: Receipt[]; renders: Render[]
}
export type Session = {
  id: string; revision: number; brief: Brief; finalized: boolean; renders: Render[]
  versions: { plan: Plan; status: string }[]
  feedback: { text: string; category: string; preview_id: string | null }[]
}
export type SessionItem = { id: string; objective: string; status: string }
export type Skill = { id: string; name: string; description: string }
export type Reference = {
  id: string; status: string; error: string | null; stage: string; notes: string[]; cached: boolean;
  metrics: null | { sampled_us: number; average_shot_us: number; cuts_per_minute: number; colours: string[] }
}

export async function directorRequest<T>(path: string, method = "GET", body?: unknown, consent = false): Promise<T> {
  const headers = new Headers()
  if (body !== undefined) headers.set("Content-Type", "application/json")
  if (consent) headers.set("X-Reelio-Director-Consent", "user-approved")
  const response = await fetch(`/api${path}`, { cache: "no-store", method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  if (!response.ok) {
    const problem: { detail?: string | { loc: string[]; msg: string }[] } | null = await response.json().catch(() => null)
    const message = typeof problem?.detail === "string" ? problem.detail : problem?.detail?.map((item) => `${item.loc.slice(1).join(".")} ${item.msg}`).join(" ")
    throw new ProjectRequestError(response.status, message || `Reelio request failed (${response.status}).`)
  }
  return response.json() as Promise<T>
}
