import type { MediaAsset } from "./projects"
import type { Storyboard } from "./scene"

export type Shot = {
  seconds: number
  text: string
  visual: string
  movement: "still" | "gentle" | "dynamic"
  audio: string
  template: string
  tool: "Remotion" | "FFmpeg"
  media?: string
  sound?: string
  approved?: boolean
}
export const templates = [
  "hero-introduction",
  "feature-highlight",
  "product-reveal",
  "call-to-action",
  "outro",
]
export function localBoard(brief: string, media: MediaAsset[], motion: boolean): Shot[] {
  const parts = brief
    .split(/[.!?\n]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  const names = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
  ]
  const numbered = brief
    .toLowerCase()
    .replace(/\b[a-z]+\b/g, (word) => (names.includes(word) ? String(names.indexOf(word)) : word))
  const duration = Number(numbered.match(/(\d+)[ -]?(?:s\b|second)/)?.[1]) || 9
  const count = Math.min(
    12,
    Number(numbered.match(/(\d+)[ -]?scene/)?.[1]) || Math.max(parts.length, media.length, 3),
  )
  const topic =
    brief
      .split(/(?:about|on the topic of)\s+/i)
      .pop()
      ?.trim()
      .replace(/[.!?]$/, "")
      .slice(0, 85) || "Untitled"
  const phrases = topic
    .split(/[,;:]/)
    .map((s) => s.trim())
    .filter(Boolean)
  return Array.from({ length: count }, (_, i) => {
    const title = media[i]?.filename.replace(/\.[^.]+$/, "").replace(/[-_]+/g, " ")
    const text =
      (parts.length > 1 ? parts[i] : undefined) ??
      title ??
      phrases[i] ??
      (i === count - 1 ? "Discover " + topic : "A closer look at " + topic)
    return {
      text: text.slice(0, 100),
      seconds: Math.min(30, Math.max(1, Math.round((duration / count) * 10) / 10)),
      visual: media[i]?.filename ?? "Animated title on a dark canvas",
      movement: i === 1 ? "dynamic" : "gentle",
      audio: "Silence",
      media: media[i]?.id,
      template: i === 0 ? "hero-introduction" : i === count - 1 ? "outro" : "feature-highlight",
      tool: motion ? "Remotion" : "FFmpeg",
    }
  })
}

export function storyboard(brief: string, shots: Shot[], aspect: Storyboard["aspect_ratio"]): Storyboard {
  const scenes = shots.map((shot, i) => {
    if (!shot.text.trim() || shot.seconds < 1 || shot.seconds > 30)
      throw new Error("Scene " + (i + 1) + " needs text and a duration from 1 to 30 seconds.")
    if (shot.media && !shot.approved)
      throw new Error("Approve the media in scene " + (i + 1) + " before assembly.")
    return {
      template: shot.template,
      description: shot.visual,
      audio_cue: shot.audio,
      audio_asset_id: shot.sound || null,
      tool: shot.tool,
      options: {
        title: shot.text,
        assets: shot.media ? [shot.media] : [],
        duration_us: Math.round(shot.seconds * 1e6),
        intensity: { still: 0, gentle: 0.5, dynamic: 1 }[shot.movement],
      },
    }
  })
  return {
    objective: brief,
    aspect_ratio: aspect,
    target_duration_us: scenes.reduce((n, s) => n + s.options.duration_us, 0),
    scenes,
  }
}

// Offline stand-ins let the user check identity, framing and shot timing without an upload.
export async function illustratedFrame(seed: string, index: number, reference?: string) {
  const canvas = document.createElement("canvas")
  canvas.width = 1280
  canvas.height = 720
  const c = canvas.getContext("2d")!
  const hue = (Array.from(seed).reduce((s, l) => s + l.charCodeAt(0), 0) + index * 29) % 360
  const sky = c.createLinearGradient(0, 0, 0, 650)
  sky.addColorStop(0, "hsl(" + hue + " 58% 25%)")
  sky.addColorStop(1, "#ffb77b")
  c.fillStyle = sky
  c.fillRect(0, 0, 1280, 720)
  c.fillStyle = "#fff5bc"
  c.beginPath()
  c.arc(810, 330 - (index % 3) * 73, 130, 0, Math.PI * 2)
  c.fill()
  for (let i = 0; i < 4; i++) {
    c.fillStyle = ["#85577f", "#593963", "#31234b", "#161730"][i]
    c.beginPath()
    c.moveTo(0, 720)
    for (let x = 0; x <= 1280; x += 8)
      c.lineTo(x, 380 + i * 85 + Math.sin(x / 155 + index + i * 4) * 44 + Math.cos(x / 81 + i) * 18)
    c.lineTo(1280, 720)
    c.fill()
  }
  if (index < 0) {
    c.clearRect(0, 0, 1280, 720)
    c.fillStyle = "#111732"
    c.beginPath()
    c.arc(640, 260, 94, 0, Math.PI * 2)
    c.fill()
    c.beginPath()
    c.moveTo(640, 266)
    c.lineTo(811, 620)
    c.lineTo(474, 620)
    c.fill()
    c.fillStyle = "hsl(" + hue + " 89% 65%)"
    c.fillRect(569, 340, 142, 32)
    c.beginPath()
    c.moveTo(597, 350)
    c.lineTo(254, 412)
    c.lineTo(389, 342)
    c.fill()
  } else if (reference) {
    const img = new Image()
    img.src = reference
    await img.decode()
    const scale = Math.min(700 / img.width, 360 / img.height)
    c.drawImage(
      img,
      400 + (index % 3) * 80 - (img.width * scale) / 2,
      650 - img.height * scale,
      img.width * scale,
      img.height * scale,
    )
  }
  const blob = await new Promise<Blob>((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Cannot create frame."))), "image/png"),
  )
  return new File([blob], index < 0 ? "Character.png" : "Keyframe-" + (index + 1) + ".png", {
    type: "image/png",
  })
}
