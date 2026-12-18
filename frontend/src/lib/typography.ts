import { request } from "@/lib/projects"

export type Preset = "minimal" | "cinematic" | "bold" | "podcast" | "keyword_highlight" | "karaoke"
export const presets: [Preset, string][] = [
  ["minimal", "Minimal"], ["cinematic", "Cinematic"], ["bold", "Bold"],
  ["podcast", "Podcast"], ["keyword_highlight", "Keyword highlight"], ["karaoke", "Karaoke"],
]
type Model = "tiny" | "base" | "small"
export type ModelSizes = Record<Model, number>

export type Animation = "none" | "fade" | "pop" | "slide" | "reveal"
export type Accent = {index:number; colour?:string|null; scale:number; glow:number; animation:Animation;duration_ms:number}
export type TextStyle = {
  animation?: Animation
  accents?: Accent[]
  duration_ms?:number
  glow?:number
  font_family: string
  font_size: number
  font_weight: "normal" | "bold"
  colour: string
  background: string | null
  x: number
  y: number
  alignment: "left" | "center" | "right"
  outline: number
  shadow: number
  opacity: number
  effect: "none" | "highlight" | "karaoke"
  accent: string
  keywords: string[]
}

export const defaultStyle: TextStyle = {
  font_family: "DejaVu Sans", font_size: 42, font_weight: "normal", colour: "#FFFFFF",
  background: null, x: 50, y: 90, alignment: "center", outline: 2, shadow: 0,
  opacity: 100, effect: "none", accent: "#FFD65C", keywords: [],
}

type TimedText = { text: string; start_us: number; end_us: number }
type TranscriptSegment = TimedText & { id: string }
export type TextElement = TimedText & { id: string; asset_id: string | null; style: TextStyle }
type PreviewCue = TimedText & {
  element_id: string
  clip_id: string | null
  style: TextStyle
  words: TimedText[]
}
export type TypographyPage = {
  revision: number
  elements: TextElement[]
  spans: { element_id: string; clip_id: string | null; start_us: number; end_us: number }[]
  active: PreviewCue[]
  next_offset: number | null
}
export type Transcript = {
  id: string
  asset_id: string
  model: Model
  language: string
  revision: number
  segments: TranscriptSegment[]
  next_offset: number | null
}
export type TranscriptionJob = {
  id: string
  status: "queued" | "running" | "succeeded" | "failed"
  stage: "checking_cache" | "extracting_audio" | "transcribing" | null
  transcript_id: string | null
  cached: boolean
  error: string | null
}
type Receipt = { revision: number; text_count: number; element_id: string | null }

function projectPath(id: string, path: string) {
  return "/" + encodeURIComponent(id) + path
}

function mutate<T>(id: string, path: string, body: object, method = "POST") {
  return request<T>(projectPath(id, path), {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  })
}

export async function modelSizes(signal: AbortSignal): Promise<ModelSizes> {
  const response = await fetch("/api/typography/models", { signal, cache: "no-store" })
  if (!response.ok) throw new Error("Could not load the transcription model catalog.")
  return response.json()
}

export function startTranscription(id: string, options: object) {
  return mutate<TranscriptionJob>(id, "/transcriptions", options)
}

export function getTranscription(id: string, jobId: string | undefined, signal: AbortSignal) {
  const suffix = jobId ? "/" + encodeURIComponent(jobId) : ""
  return request<TranscriptionJob>(projectPath(id, "/transcriptions" + suffix), { signal })
}

export function getTranscript(id: string, transcriptId: string, offset: number, signal: AbortSignal) {
  return request<Transcript>(projectPath(id, "/transcripts/" + encodeURIComponent(transcriptId) + "?offset=" + offset), { signal })
}

export function correctTranscript(id: string, transcript: Transcript, offset: number, segmentId: string, text: string) {
  const path = "/transcripts/" + encodeURIComponent(transcript.id) + "/segments/" + encodeURIComponent(segmentId)
  return mutate<Transcript>(id, path + "?offset=" + offset, { revision: transcript.revision, text }, "PATCH")
}

export function loadTypography(id: string, offset: number, time: number, signal: AbortSignal) {
  return request<TypographyPage>(projectPath(id, "/typography?offset=" + offset + "&at_us=" + time), { signal })
}

export function generateCaptions(id: string, body: object) {
  return mutate<Receipt>(id, "/typography/generate", body)
}

export function saveText(id: string, element: string | undefined, body: object) {
  return mutate<Receipt>(id, element ? "/typography/" + encodeURIComponent(element) : "/typography", body, element ? "PATCH" : "POST")
}

export function deleteText(id: string, element: string, revision: number) {
  return mutate<Receipt>(id, "/typography/" + encodeURIComponent(element) + "/delete", { revision })
}

export function styleText(id: string, element: string, body: object) {
  return mutate<Receipt>(id, "/typography/" + encodeURIComponent(element) + "/style", body)
}
