export const presets = {
  "classic-blur": "Classic Blur",
  "cinematic-blur": "Cinematic Blur",
  "dynamic-fill": "Dynamic Fill",
  "anime-shorts": "Anime Shorts",
  "podcast-shorts": "Podcast Shorts",
}
export type Preset = keyof typeof presets
export const modes = {
  blur: "Dynamic blurred video", fill: "Dynamic unblurred video", mirror: "Mirrored video",
  image: "Static image", video: "Custom video", solid: "Solid color", gradient: "Gradient",
}
export type Background = {
  mode: keyof typeof modes
  asset_id: string | null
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
