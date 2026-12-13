import { request, type TimelineState } from "@/lib/projects"

export type AudioRole = "dialogue" | "music" | "voiceover" | "effects"
export type Enhancement = { normalize: boolean; compress: boolean; denoise: boolean; speech_focus?: boolean }
export type AudioClip = {
  id: string
  asset_id: string | null
  sound: string | null
  timeline_start_us: number
  source_start_us: number
  source_end_us: number
  duration_us: number | null
  gain_db: number
  fade_in_us: number
  fade_out_us: number
  mute: boolean
  keyframes: { offset_us: number; gain_db: number }[]
  enhancement: Enhancement
}
export type AudioTrack = { id: string; name: string; role: AudioRole; gain_db: number; mute: boolean; solo: boolean; clips: AudioClip[] }
export type Ducking = {
  music_track_id: string; dialogue_track_id: string | null; threshold_db: number
  intensity: number; attack_ms: number; release_ms: number
}
export type AudioMix = {
  tracks: AudioTrack[]
  source_gain_db: number
  source_mute: boolean
  source_solo: boolean
  source_enhancement: Enhancement
  detached: string[]
  ducking: Ducking | null
}
export type Sound = { id: string; duration_us: number }

export const roles: [AudioRole, string][] = [
  ["music", "Music"], ["dialogue", "Dialogue"], ["voiceover", "Voiceover"], ["effects", "Sound effects"],
]

export const audioLength = (clip: AudioClip) => clip.duration_us ?? clip.source_end_us - clip.source_start_us

export function editAudio(projectId: string, revision: number, edit: object) {
  return request<TimelineState>(`/${encodeURIComponent(projectId)}/audio/edits`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ revision, edit }),
  })
}
