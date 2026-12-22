import { categories } from "./shortTemplates"
export const presets = Object.fromEntries(categories.Backgrounds.map((t) => [t.id, t.name]))
export type Preset = keyof typeof presets
export const modes = {
  blur: "Dynamic Blur",
  fill: "Dynamic Fill",
  still: "Standstill Source",
  mirror: "Mirrored video",
  image: "Static image",
  video: "Custom video",
  solid: "Solid color",
  gradient: "Gradient",
}
export type Background = {
  mode: keyof typeof modes
  asset_id: string | null
  still_us?: number
  width: 720 | 1080
  blur: number
  zoom: number
  brightness: number
  saturation: number
  opacity: number
  x: number
  y: number
  color: string
  color_end: string
  scale: number
  foreground_x: number
  foreground_y: number
  contrast: number
  border: number
  border_color: string
  radius: number
  shadow: number
}
