import { request } from "@/lib/projects"
import type { MotionElement } from "../../../renderer/src/motion"

export type { Easing, MotionElement, Transform } from "../../../renderer/src/motion"
export type Preset = { name: string; label: string; kind: MotionElement["kind"] }
type Transition = {
  id: string; kind: string; from_clip_id: string; to_clip_id: string
  duration_us: number; colour: string; direction: string
}
export type MotionView = {
  revision: number
  elements: MotionElement[]
  transitions: Transition[]
  windows: Record<string, [number, number, number]>
}
export type MotionReceipt = { revision: number; element_id: string | null; motion_count: number; transition_count: number }

export async function listMotionPresets(signal: AbortSignal): Promise<Preset[]> {
  const response = await fetch("/api/motion/presets", { signal, cache: "no-store" })
  if (!response.ok) throw new Error("Could not load the motion presets.")
  return response.json()
}

export function readMotion(id: string, signal: AbortSignal) {
  return request<MotionView>("/" + encodeURIComponent(id) + "/motion", { signal })
}

export function mutateMotion(id: string, path: string, body: object, method = "POST") {
  return request<MotionReceipt>("/" + encodeURIComponent(id) + "/motion" + path, {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  })
}

export const defaultTransform: MotionElement["transform"] = {
  x: 50, y: 50, width: 70, height: 25, anchor_x: 50, anchor_y: 50, scale: 1, rotation: 0, opacity: 1,
}
export const defaultProperties: MotionElement["properties"] = {
  text: "", subtitle: "", colour: "#FFFFFF", background: "#19233B", accent: "#72E6BB",
  font_family: "DejaVu Sans", font_size: 54, font_weight: "bold", image_asset_id: null,
  from_value: 0, to_value: 100, progress: 100, bars: [],
}
