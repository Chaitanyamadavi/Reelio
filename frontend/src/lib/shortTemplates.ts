import definitions from "../../../backend/reelio_core/templates.json"
import type { MediaAsset } from "./projects"
import type { Style } from "./clipping"
import type { Background } from "./background"

export type Category = "Custom" | "Anime" | "Cinematic" | "Podcast" | "Gaming" | "Product"
export type PortableTemplate = { schema_version: 1; name: string; category: Category; recipe: EditRecipe }
export type SavedTemplate = { id: string; version: number; template: PortableTemplate }
export type Template = {
  saved?: SavedTemplate
  id: string
  category: string
  style: Partial<Style> & { name: string }
  name: string
  needs: string
  background?: Partial<Background>
  composition?: "showcase" | "split" | "facecam"
}
export const templates: Template[] = Object.entries(definitions).map(([id, t]) => ({
  id,
  ...t,
  name: t.style.name,
})) as Template[]
export const groups = [...new Set(templates.map((t) => t.category))]
export const categories = Object.fromEntries(
  groups.map((group) => [group, templates.filter((t) => t.category === group)]),
)
export const byId = Object.fromEntries(templates.map((t) => [t.id, t]))
export type Starter = { template: Template } & (
  | { file: File; auto?: boolean; subtitles?: File }
  | { project: string; asset: MediaAsset; whole: boolean; width?: 720 | 1080 }
)
export type EditRecipe = {
  schema_version: 1
  intensity: "minimal" | "balanced" | "aggressive" | "cinematic"
  music_id?: string | null
  background?: "template" | "blur" | "fill" | "crop"
  tracking?: "template" | "auto" | "face" | "action" | "center"
  origin?: { id: string; version: number; name: string }
  shot_interval_ms?: number | null
  effect?: "vignette" | "film-grain" | "glow" | "diffusion" | "letterbox" | null
  normalize?: boolean
  caption?: { x: number; y: number; size: number; colour: string; bold: boolean; outline: number } | null
  zoom?: number
  shake?: number
  grade?: Style["grade"]
  beat_sync?: boolean
  ducking?: boolean
  stabilize?: boolean
  sound_effects?: boolean
  speed?: "auto" | "off" | "slow_motion"
  transitions?: "context" | "off" | "crossfade" | "wipe" | "scale" | "fade_through_colour"
  typography?: "template" | "fade" | "slide" | "pop" | "reveal"
}
export type Look = {
  canvas?: import("./canvas").Canvas
  recipe?: EditRecipe
  importingMusic?: boolean
  crop?: boolean
  template_id?: string
  width?: 720 | 1080
  background?: Background
  clear_background?: boolean
  showcase?: Showcase
  facecam_id?: string
  hook?: string
}

export type Branding = { channel: string; handle: string; headline: string; avatar?: string }
export type Showcase = Omit<Branding, "avatar"> & {
  still_us: number
  dim: number
  window: number
  artwork_id?: string
  avatar_id?: string
}

export type ShortOptions = {
  canvas?: import("./canvas").Canvas
  recipe?: EditRecipe
  window: { min_seconds: number; max_seconds: number }
  pacing: "off" | "balanced" | "brisk"
  captions: "saved" | "off" | "full"
  skipRejected: boolean
  whole?: boolean
  crop?: boolean
  width?: 720 | 1080
  background?: Background
  hook?: string
}

export function treatment(
  template: Template,
  camera: string,
  showcase: Showcase | undefined,
  facecam_id: string | undefined,
  options: ShortOptions,
) {
  const style = template.style
  return {
    options,
    template_id: template.id,
    background: options.background,
    hook: options.hook,
    style: {
      ...style,
      name: template.name,
      cut: options.whole
        ? "off"
        : options.pacing === "off" && style.cut === "shots"
          ? "shots"
          : options.pacing,
      camera: camera || style.camera || "center",
      captions: options.captions === "off" ? null : style.captions === undefined ? "podcast" : style.captions,
      camera_intensity:
        options.pacing === "brisk"
          ? Math.max(0.65, style.camera_intensity ?? 0.1)
          : (style.camera_intensity ?? 0.1),
    },
    split_screen: template.composition === "split",
    showcase,
    facecam_id,
  }
}

export function initialLook(t: Template, asset: MediaAsset, width: 720 | 1080): Look {
  const learned = t.saved && libraryRecipe(t.saved)
  const bg = (
    learned?.background === "blur"
      ? byId["classic-blur"].background
      : learned?.background === "fill"
        ? byId["dynamic-fill"].background
        : t.background
  ) as Background | undefined
  return {
    template_id: t.id,
    width,
    recipe: learned && { ...learned, background: "template" },
    crop: learned?.background === "crop" || t.id === "full-screen-crop",
    background: bg ? { ...bg, width, asset_id: bg.mode === "still" ? asset.id : null } : undefined,
  }
}

export function incomplete(look: Look) {
  const bg = look.background
  return !!(
    look.importingMusic ||
    (bg && ["image", "video"].includes(bg.mode) && !bg.asset_id) ||
    (look.template_id && byId[look.template_id]?.composition === "facecam" && !look.facecam_id)
  )
}

export function libraryRecipe(entry: SavedTemplate): EditRecipe {
  return {
    ...entry.template.recipe,
    origin: { id: entry.id, version: entry.version, name: entry.template.name },
  }
}
export function asTemplate(saved: SavedTemplate): Template {
  const { name, category } = saved.template
  return {
    ...byId["clean-captions"],
    name,
    category: "My templates",
    needs: category + " · v" + saved.version,
    saved,
  }
}
export const templateKey = (t: Template) => t.saved?.id ?? t.id
