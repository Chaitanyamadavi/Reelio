import type { Brand, Scene } from "../../../renderer/src/scene"
import { request, type ExportStatus, type RenderMode } from "@/lib/projects"
import type { Aspect } from "@/lib/camera"

export type { Brand, Layer, Scene } from "../../../renderer/src/scene"

export type Options = {
  title: string; subtitle?: string; detail?: string
  assets?: string[]; duration_us: number; intensity?: number
}

export type BoardShot = {
  tool?: "Remotion"|"FFmpeg"
  template: string; description?: string; required_assets?: string[]
  narration?: string; audio_cue?: string; audio_asset_id?: string | null
  transition?: Scene["transition"]; options: Options
}
export type Storyboard = { objective?: string; target_duration_us: number; aspect_ratio: Aspect; scenes: BoardShot[] }

export const brandDefaults: Brand = {
  primary: "#5654CC", secondary: "#292653", accent: "#74EDD2", background: "#111123",
  text: "#FFFFFF", font_family: "DejaVu Sans", radius: 24, shadow: "soft", logo_asset_id: null,
}

export const labelOf = (id: string) => id.replaceAll("-", " ").replace(/\b\w/g, (letter) => letter.toUpperCase())

export function scenePost<T>(project: string, path: string, body: object, headers?: Record<string, string>) {
  return request<T>(`/${project}/scenes${path}`, {
    method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body),
  })
}

export function previewScene(project: string, revision: number, mode?: RenderMode, scene_id?: string) {
  return scenePost<ExportStatus>(project, "/preview", { revision, mode, scene_id })
}
