import { localBoard } from "./create"
import type { MediaAsset } from "./projects"

export const modes = {
  text: ["Text to video", "Animate a headline or generate a scene from a prompt."],
  image: ["Image to video", "Move the camera across a photograph or illustration."],
  stylize: ["Video stylization", "Transform moving footage while retaining its timing."],
  screenshot: ["Screenshot animation", "Frame a screen and move across its details."],
  product: ["Product ad", "Showcase a product with a reveal and a call to action."],
  promo: ["Website or app promo", "Use screenshots or a screen recording to demonstrate features."],
  intro: ["Cinematic intro", "Open with a title reveal and a slow fade."],
  outro: ["Cinematic outro", "Close with a message fading to black."],
  background: ["Generate background", "Create an animated background for an edit."],
  replace: ["Replace background", "Key a color out of the foreground and composite a new backdrop."],
} as const

export type Mode = keyof typeof modes
export type Engine = "motion" | "manual" | "comfyui" | "comfy_api"
export type Model = {
  id: string
  engine: Engine
  model: string
  source: "image" | "video" | null
  reference: boolean
  destination: string
  usd: number
  problem: string
}
export type Shot = {
  workflow: Mode
  prompt: string
  seconds: number
  engine: Engine
  profile: string | null
  source_id: string | null
  take_id: string | null
  background_id: string | null
  offset_ms: number
  movement: string
  style: string
  variant: number
  key_colour: string
}
export type Continuity = { direction: string; reference_id: string | null; accent: string; seed: number }
export type Task = { id: string; action: { shot: Shot; continuity: Continuity; regenerated_from?: string } }
type Take = { asset_id: string; model: string; estimated_usd: number; reused: boolean }
export type Run = {
  id: string
  status: string
  workflow: { name: string; tasks: Task[]; revision: number }
  tasks: Record<
    string,
    { status: string; message: string; progress: number; attempts: number; artifact: Take | null }
  >
}
export type History = { id: string; name: string; status: string; updated_at: number }
export type Quote = {
  prompt: string
  seed: number
  model: string
  destination: string
  disclosure: string
  estimated_usd: number
  uploads: string[]
  digest: string
}

export function blank(workflow: Mode): Shot {
  return {
    workflow,
    engine: "motion",
    profile: null,
    prompt: "",
    seconds: 4,
    source_id: null,
    background_id: null,
    take_id: null,
    offset_ms: 0,
    style: "cinema",
    movement: "push",
    variant: 0,
    key_colour: "#00FF00",
  }
}

export function storyboard(brief: string, first: Shot, assets: MediaAsset[]): Shot[] {
  const input = assets.find((a) => a.id === first.source_id)
  const draft = localBoard(brief, [], false)
  let elapsed = 0
  return draft.map((s, i, all) => {
    const shot = {
      ...first,
      prompt: s.text,
      seconds: Math.round((i + 1) * s.seconds) - elapsed,
      variant: first.variant + i,
    }
    if (first.workflow === "product" || first.workflow === "promo") {
      if (i === all.length - 1 && !/[.!?\n].+/.test(brief)) shot.prompt = "Discover " + brief.slice(0, 55)
      shot.movement = i % 2 ? "pull" : "push"
    }
    if (input?.kind === "video" && input.duration_us) {
      const time = first.offset_ms + elapsed * 1000
      shot.offset_ms = time * 1000 < input.duration_us ? time : first.offset_ms
    }
    elapsed += shot.seconds
    return shot
  })
}

export const dollars = (value: number) =>
  "$" + value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 })
export const problem = (error: unknown) =>
  error instanceof Error ? error.message : "Could not complete generation."
export async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch("/api/" + path, {
    signal,
    cache: "no-store",
    ...(body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  })
  const data = await res.json()
  if (!res.ok)
    throw new Error(
      Array.isArray(data.detail)
        ? data.detail.map((e: { msg: string }) => e.msg).join(" · ")
        : (data.detail ?? "Generation failed."),
    )
  return data
}
