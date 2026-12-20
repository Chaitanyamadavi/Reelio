import type { Style } from "./clipping"

export type Template = {
  name: string
  caption: string
  needs: string
  camera: Style["camera"]
  intensity: number
  grade?: string
  composition?: "showcase" | "split" | "facecam"
}

export const categories: Record<string, Template[]> = {
  Anime: [
    {
      name: "Anime Showcase",
      caption: "bold",
      camera: "fit",
      intensity: 0,
      composition: "showcase",
      needs: "Source still or artwork · channel",
    },
    {
      name: "Anime Kinetic",
      caption: "bold",
      camera: "center",
      intensity: 0.48,
      grade: "soft-portrait",
      needs: "Dialogue for timed phrases · reaction punch-in",
    },
    {
      name: "Action Highlight",
      caption: "karaoke",
      camera: "action",
      intensity: 0.72,
      grade: "high-contrast",
      needs: "Moving subject · action tracking",
    },
  ],
  Podcast: [
    {
      name: "Clean Captions",
      caption: "podcast",
      camera: "center",
      intensity: 0,
      needs: "Dialogue · centered crop",
    },
    {
      name: "Speaker Focus",
      caption: "keyword_highlight",
      camera: "face",
      intensity: 0.35,
      grade: "natural",
      needs: "Visible speaker · OpenCV or center fallback",
    },
    {
      name: "Two-Speaker Split",
      caption: "bold",
      camera: "fit",
      intensity: 0,
      composition: "split",
      needs: "Two speakers in opposite halves",
    },
  ],
  Movie: [
    {
      name: "Cinematic Scene",
      caption: "cinematic",
      camera: "fit",
      intensity: 0,
      grade: "cinematic",
      needs: "Wide scene · full frame",
    },
    {
      name: "Dialogue Moment",
      caption: "minimal",
      camera: "face",
      intensity: 0.16,
      grade: "warm-film",
      needs: "Dialogue · OpenCV or center fallback",
    },
    {
      name: "Reveal",
      caption: "bold",
      camera: "center",
      intensity: 0.93,
      grade: "teal-and-orange",
      needs: "Centered subject · zoom in",
    },
  ],
  eSports: [
    { name: "Gameplay Focus", caption: "minimal", camera: "fit", intensity: 0, needs: "Gameplay · full HUD" },
    {
      name: "Gameplay + Facecam",
      caption: "bold",
      camera: "fit",
      intensity: 0,
      composition: "facecam",
      needs: "Synchronized facecam video",
    },
    {
      name: "Clutch Highlight",
      caption: "karaoke",
      camera: "action",
      intensity: 0.9,
      grade: "cool-documentary",
      needs: "Gameplay · action tracking",
    },
  ],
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
  window: { min_seconds: number; max_seconds: number }
  pacing: "off" | "balanced" | "brisk"
  captions: "saved" | "off" | "full"
  skipRejected: boolean
}

export function treatment(template: Template, camera: string, showcase: Showcase | undefined, facecam_id: string | undefined, options: ShortOptions) {
  return {
    options,
    style: {
      name: template.name,
      cut: options.pacing,
      camera: camera || template.camera,
      captions: options.captions === "off" ? null : template.caption,
      caption_y: template.name === "Anime Kinetic" ? 55 : 79,
      camera_intensity: options.pacing === "brisk" ? Math.max(0.65, template.intensity) : template.intensity,
      grade: template.grade,
      motion_intensity: 0,
    },
    split_screen: template.composition === "split",
    showcase,
    facecam_id,
  }
}
